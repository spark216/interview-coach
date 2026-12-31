import copy
import json
import tempfile
import unittest
from importlib.util import find_spec
from pathlib import Path
from unittest.mock import patch

from scripts.synthetic_context_config import example_config
from scripts.asr_context_eval import (
    compile_context_arms, prepare, score_predictions, stable_hash, term_occurrences,
)


def fake_builder(resume_text, question_text="", *, confirmed_terms=()):
    return {"hotwords": ["LoRA", "低秩适配"], "whisper_prompt": "LoRA, 低秩适配",
            "profile_hash": stable_hash([resume_text, question_text, list(confirmed_terms)]),
            "catalog_version": "test", "suggestions": [{"canonical": "QLoRA"}]}


class ASRContextEvaluationTests(unittest.TestCase):
    def setUp(self):
        self.terms = [{"id": "lora", "aliases": ["LoRA", "低秩适配"]},
                      {"id": "qlora", "aliases": ["QLoRA", "量化低秩适配"]},
                      {"id": "distractor_cassandra", "aliases": ["Cassandra"]}]
        self.contexts = compile_context_arms([
            {"id": "c", "resume_text": "我使用LoRA", "question_text": "说明配置"}
        ], ["Cassandra", "Quarkus"], arms=("baseline", "grounded"), build_fn=fake_builder)
        self.references = [
            {"case_id": "a", "context_id": "c", "source_id": "s1", "language": "mixed",
             "slice": "positive", "reference_text": "我用 LoRA", "tracked_term_ids": ["lora", "distractor_cassandra"]},
            {"case_id": "b", "context_id": "c", "source_id": "s2", "language": "en",
             "slice": "positive", "reference_text": "we use LoRA", "tracked_term_ids": ["lora", "distractor_cassandra"]},
            {"case_id": "c", "context_id": "c", "source_id": "s1", "language": "none",
             "slice": "nonspeech", "reference_text": "", "tracked_term_ids": ["lora", "distractor_cassandra"]},
        ]
        self.audio = [{"case_id": row["case_id"], "audio_sha256": stable_hash(row["case_id"]), "duration_s": 1.0}
                      for row in self.references]
        self.predictions = []
        for reference in self.references:
            for context in self.contexts:
                baseline_text = {"a": "我用 Laura", "b": "we use Laura", "c": "LoRA"}[reference["case_id"]]
                self.predictions.append({"case_id": reference["case_id"], "arm": context["arm"],
                                         "model_id": "m", "model_revision": "r1", "status": "ok",
                                         "text": baseline_text if context["arm"] == "baseline" else reference["reference_text"],
                                         "context_hash": context["context_hash"],
                                         "audio_sha256": stable_hash(reference["case_id"]),
                                         "decoding_hash": stable_hash({"beams": 1}),
                                         "latency_s": .2 if context["arm"] == "baseline" else .4})

    def score(self, predictions=None, **kwargs):
        return score_predictions(self.references, predictions if predictions is not None else self.predictions,
                                 self.contexts, terms=self.terms,
                                 required_arms=("baseline", "grounded"),
                                 audio_manifest=kwargs.pop("audio_manifest", self.audio), bootstrap_samples=40, **kwargs)

    def test_reference_isolation_projects_only_approved_context_fields(self):
        calls = []
        def spy(*args, **kwargs):
            calls.append((args, kwargs))
            return fake_builder(*args, **kwargs)
        contexts = [{"id": "c", "resume_text": "LoRA project", "question_text": "Explain",
                     "reference_text": "SECRET ANSWER ONE", "answer": "SECRET ANSWER TWO"}]
        first = compile_context_arms(contexts, ["Cassandra"], build_fn=spy)
        contexts[0]["reference_text"] = "CHANGED ANSWER"
        contexts[0]["answer"] = "ALSO CHANGED"
        second = compile_context_arms(contexts, ["Cassandra"], build_fn=spy)
        self.assertEqual(first, second)
        self.assertEqual(calls, [(("LoRA project", "Explain"), {"confirmed_terms": ()})] * 2)
        self.assertNotIn("SECRET", json.dumps(first))

    def test_prepare_separates_reference_tts_and_inference_and_refuses_overwrite(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "prepared"
            config_path = Path(directory) / "fixture.json"
            config_path.write_text(json.dumps(example_config()), encoding="utf-8")
            result = prepare(config_path, output, build_fn=fake_builder)
            self.assertEqual((result["cases"], result["speech_cases"], result["sources"]), (26, 24, 6))
            inference = [json.loads(line) for line in (output / "inference.jsonl").read_text(encoding="utf-8").splitlines()]
            self.assertEqual(len(inference), 26 * 4)
            forbidden = {"reference_text", "text", "language", "slice", "tracked_term_ids"}
            self.assertTrue(all(not forbidden.intersection(row) for row in inference))
            tts = json.loads((output / "tts_config.json").read_text(encoding="utf-8"))
            self.assertEqual(len(tts["items"]), 24)
            self.assertTrue(all(item["language"] != "none" for item in tts["items"]))
            audio_cases = [json.loads(line) for line in (output / "audio_cases.jsonl").read_text(encoding="utf-8").splitlines()]
            self.assertEqual(len(audio_cases), 26)
            self.assertEqual({row["case_id"] for row in audio_cases if row["audio_kind"] == "tts"},
                             {row["id"] for row in tts["items"]})
            controls = {row["case_id"]: row for row in audio_cases if row["audio_kind"] != "tts"}
            self.assertEqual(controls, {"CTX25": {"case_id": "CTX25", "audio_kind": "silence", "duration_s": 5},
                                        "CTX26": {"case_id": "CTX26", "audio_kind": "noise_only", "duration_s": 5}})
            self.assertTrue(all(set(row) <= {"case_id", "audio_kind", "duration_s"} for row in audio_cases))
            self.assertEqual(result["audio_cases_sha256"], stable_hash(audio_cases))
            self.assertEqual(len(result["tts_config_sha256"]), 64)
            with self.assertRaises(FileExistsError):
                prepare(config_path, output, build_fn=fake_builder)

    def test_public_generator_never_uses_a_private_catalog(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = example_config()
            cfg = root / "config.json"
            cfg.write_text(json.dumps(config), encoding="utf-8")
            with patch("interview_data_factory.asr_context.DEFAULT_CATALOG", root / "absent.json"):
                prepare(cfg, root / "prepared")
            rows = (root / "prepared/context_arms.jsonl").read_text(encoding="utf-8").splitlines()
            self.assertEqual({json.loads(line)["catalog_version"] for line in rows}, {"public_demo_v1"})
            config["catalog_profile"] = "unexpected"
            cfg.write_text(json.dumps(config), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "catalog profile"):
                prepare(cfg, root / "wrong")

    def test_prepare_rejects_implicit_or_conflicting_control_types_before_writing(self):
        original = example_config()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for index, mutate in enumerate((lambda c: c["items"][-1].pop("audio_control"),
                                            lambda c: c["items"][0].update(audio_control="silence"),
                                            lambda c: c["items"][-1].update(duration_s=-1))):
                config = copy.deepcopy(original)
                mutate(config)
                path = root / (str(index) + ".json")
                path.write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
                output = root / ("prepared" + str(index))
                with self.assertRaises(ValueError):
                    prepare(path, output, build_fn=fake_builder)
                self.assertFalse(output.exists())

    def test_longest_alias_wins_and_short_names_do_not_match_substrings(self):
        counts = term_occurrences("量化低秩适配与QLoRA，然后LoRA和低秩适配。Laura在wall旁。", self.terms)
        self.assertEqual(counts["qlora"], 2)
        self.assertEqual(counts["lora"], 2)
        self.assertEqual(term_occurrences("Laura explained a wall", self.terms)["lora"], 0)

    def test_optional_related_arm_uses_engine_budget_and_at_most_four_proposals(self):
        calls = []
        def builder(resume, question, *, confirmed_terms=()):
            calls.append(list(confirmed_terms))
            result = fake_builder(resume, question, confirmed_terms=confirmed_terms)
            result["suggestions"] = [{"term": "term" + str(index)} for index in range(10)]
            return result
        rows = compile_context_arms([{"id": "c", "resume_text": "LoRA", "confirmed_terms": ["existing"]}],
                                    ["Cassandra"], arms=("baseline", "grounded", "budgeted_related"), build_fn=builder)
        self.assertEqual(calls, [["existing"], ["existing", "term0", "term1", "term2", "term3"]])
        related = next(row for row in rows if row["arm"] == "budgeted_related")
        # Hint construction is delegated back to the engine, never manual append.
        self.assertEqual(related["hotwords"], ["LoRA", "低秩适配"])

    def test_unspoken_controls_do_not_contain_lexically_ambiguous_target_aliases(self):
        config = example_config()
        controls = [row for row in config["items"] if row["slice"] == "unspoken_control"]
        self.assertEqual(len(controls), 6)
        for row in controls:
            with self.subTest(case=row["id"]):
                self.assertEqual(term_occurrences(row["text"], config["terms"]), {})

    def test_occurrence_recall_and_false_insertion_denominators_are_explicit(self):
        result = self.score()
        baseline, grounded = {row["arm"]: row["overall"] for row in result["results"]}.values()
        self.assertEqual(baseline["token_edits"], 3)
        self.assertEqual(baseline["reference_tokens"], 6)
        self.assertAlmostEqual(baseline["mixed_token_error_rate"], .5)
        self.assertAlmostEqual(baseline["english_wer"], 1 / 3)
        self.assertEqual(baseline["reference_term_occurrences"], 2)
        self.assertEqual(baseline["matched_term_occurrences"], 0)
        self.assertEqual(baseline["unspoken_term_case_opportunities"], 4)
        self.assertEqual(baseline["unspoken_term_case_insertions"], 1)
        self.assertAlmostEqual(baseline["unspoken_term_case_insertion_rate"], .25)
        self.assertEqual(baseline["nonspeech_nonempty_rate"], 1.0)
        self.assertAlmostEqual(baseline["rtf"], .2)
        self.assertEqual(grounded["mixed_token_error_rate"], 0)
        self.assertEqual(grounded["term_occurrence_recall"], 1)
        self.assertAlmostEqual(result["comparisons"][0]["mixed_TER_delta"], -.5)
        self.assertEqual(result["comparisons"][0]["source_clusters"], 2)

    def test_term_precision_penalizes_repetitions_and_unspoken_words(self):
        rows = copy.deepcopy(self.predictions)
        rows[1]["text"] += " LoRA"
        rows[5].update(text="Cassandra", status="ok")
        report = self.score(rows)
        grounded = next(r["overall"] for r in report["results"] if r["arm"] == "grounded")
        self.assertEqual(grounded["predicted_term_occurrences"], 4)
        self.assertEqual(grounded["term_occurrence_precision"], .5)
        self.assertEqual(grounded["term_occurrence_recall"], 1)
        self.assertAlmostEqual(grounded["term_occurrence_f1"], 2/3)
        self.assertEqual(grounded["unspoken_term_case_insertions"], 1)
        self.assertEqual(grounded["token_insertions"], 2)
        self.assertEqual(grounded["token_deletions"] + grounded["token_substitutions"], 0)
        deltas = report["comparisons"][0]["paired_deltas"]
        self.assertEqual(deltas["term_recall"]["ci95"], [1, 1])
        self.assertEqual(deltas["unspoken_insertion"]["delta"], 0)
        self.assertEqual(deltas["mixed_TER"]["valid_draws"], 40)

    def test_undefined_term_denominators_are_not_perfect_scores(self):
        report = self.score()
        grounded = next(r for r in report["results"] if r["arm"] == "grounded")
        silent = grounded["by"]["language"]["none"]
        for metric in ("term_occurrence_precision", "term_occurrence_recall", "term_occurrence_f1"):
            self.assertIsNone(silent[metric])

    @unittest.skipUnless(find_spec("jiwer"), "optional independent ASR scorer")
    def test_jiwer_crosscheck_includes_non_speech_and_rejects_distance_drift(self):
        report = self.score(verify_jiwer=True)
        self.assertEqual(report["independent_alignment"]["verified_predictions"], len(self.predictions))
        with patch("scripts.asr_context_eval.edit_counts", return_value=(0, 0, 0)):
            with self.assertRaisesRegex(ValueError, "Independent alignment"):
                self.score(verify_jiwer=True)

    def test_missing_or_duplicate_pairs_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "Incomplete paired"):
            self.score(self.predictions[:-1])
        with self.assertRaisesRegex(ValueError, "Duplicate prediction"):
            self.score([*self.predictions, self.predictions[0]])

    def test_audio_and_context_hash_mismatch_rejected(self):
        rows = copy.deepcopy(self.predictions)
        rows[0]["audio_sha256"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "audio hash"):
            self.score(rows)
        rows = copy.deepcopy(self.predictions)
        rows[0]["context_hash"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "frozen context"):
            self.score(rows)

    def test_tampered_frozen_context_cannot_be_used(self):
        self.contexts[0]["hotwords"] = ["reference answer"]
        with self.assertRaisesRegex(ValueError, "Frozen context hash"):
            self.score()

    def test_model_revision_and_decoding_change_rejected(self):
        rows = copy.deepcopy(self.predictions)
        rows[1]["model_revision"] = "r2"
        with self.assertRaisesRegex(ValueError, "model revisions"):
            self.score(rows)
        rows = copy.deepcopy(self.predictions)
        rows[1]["decoding_hash"] = stable_hash({"beams": 5})
        with self.assertRaisesRegex(ValueError, "decoding settings"):
            self.score(rows)

    def test_missing_or_invalid_noncontext_decoding_hash_is_rejected(self):
        for value in (None, "", "unfrozen", "A" * 64):
            with self.subTest(value=value):
                rows = copy.deepcopy(self.predictions)
                for row in rows:
                    row["decoding_hash"] = value
                with self.assertRaisesRegex(ValueError, "non-context decoding SHA-256"):
                    self.score(rows)

    def test_one_pair_cannot_switch_decoding_settings_mid_report(self):
        rows = copy.deepcopy(self.predictions)
        for row in rows:
            if row['case_id'] == 'b':
                row['decoding_hash'] = stable_hash({'beams': 2})
        with self.assertRaisesRegex(ValueError, 'decoding settings'):
            self.score(rows)

    def test_speech_marked_silent_is_distinct_from_failure_and_nonspeech(self):
        rows = copy.deepcopy(self.predictions)
        rows[0].update(status='silence', text='')
        rows[2].update(status='failed', text='')
        rows[4].update(status='silence', text='')
        result = self.score(rows)
        arm = next(row for row in result['results'] if row['arm'] == 'baseline')
        metric = arm['overall']
        self.assertEqual((metric['speech_cases'], metric['speech_marked_silent']), (2, 1))
        self.assertEqual(metric['speech_silence_rate'], .5)
        self.assertEqual((metric['nonspeech_cases'], metric['nonspeech_nonempty']), (1, 0))
        self.assertEqual(metric['failed_predictions'], 1)
        self.assertEqual(metric['token_edits'], metric['reference_tokens'])
        self.assertIsNone(arm['by']['language']['none']['speech_silence_rate'])

    def test_failed_rows_are_penalized_instead_of_removed(self):
        rows = copy.deepcopy(self.predictions)
        rows[1].update(status="failed", text="")
        result = self.score(rows)
        grounded = next(row["overall"] for row in result["results"] if row["arm"] == "grounded")
        self.assertEqual(grounded["samples"], 3)
        self.assertEqual(grounded["failed_predictions"], 1)
        self.assertEqual(grounded["token_edits"], 3)
        self.assertEqual(grounded["reference_tokens"], 6)

    def test_nonfinite_latency_and_silence_with_text_are_rejected(self):
        rows = copy.deepcopy(self.predictions)
        rows[0]["latency_s"] = float("nan")
        with self.assertRaisesRegex(ValueError, "finite"):
            self.score(rows)
        rows[0].update(latency_s=.1, status="silence", text="invented speech")
        with self.assertRaisesRegex(ValueError, "empty text"):
            self.score(rows)

    def test_variant_pairing_maps_to_fixed_reference_and_requires_full_coverage(self):
        audio = [{**row, "reference_case_id": row["case_id"], "case_id": row["case_id"] + "_noise", "variant": "noise_snr10"}
                 for row in self.audio]
        rows = [{**row, "case_id": row["case_id"] + "_noise"} for row in self.predictions]
        result = self.score(rows, audio_manifest=audio)
        self.assertEqual(result["paired_cases"], 3)
        self.assertIn("noise_snr10", result["results"][0]["by"]["variant"])
        with self.assertRaisesRegex(ValueError, "every frozen reference"):
            self.score(rows, audio_manifest=audio[:-1])

    def test_development_scorer_rejects_holdout_records(self):
        self.references[0]["split"] = "test"
        with self.assertRaisesRegex(ValueError, "holdout"):
            self.score()

    def test_development_scorer_rejects_holdout_audio_manifest(self):
        self.audio[0]["split"] = "test"
        with self.assertRaisesRegex(ValueError, "holdout"):
            self.score()


if __name__ == "__main__":
    unittest.main()
