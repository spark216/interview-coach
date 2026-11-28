import tempfile
import unittest
from pathlib import Path

from interview_data_factory.annotations import AnnotationStore, RevisionConflict, validate_annotation


def sample():
    return {
        "segment_id": "s1",
        "source_segment_hash": "abc",
        "start_ms": 100000,
        "end_ms": 110000,
        "source_wav_duration_s": 120.0,
        "clip_duration_s": 10.0,
    }


def payload(revision=0, **changes):
    value = {
        "expected_revision": revision,
        "decision": "keep",
        "start_ms": 100000,
        "end_ms": 110000,
        "speaker_role": "candidate",
        "language_type": "code_switch",
        "transcript": "使用 LoRA",
        "overlap": False,
        "terms": ["LoRA"],
        "notes": "",
    }
    value.update(changes)
    return value


class AnnotationTests(unittest.TestCase):
    def test_absolute_timestamps_and_revision_history(self):
        with tempfile.TemporaryDirectory() as directory:
            store = AnnotationStore(Path(directory))
            record = store.save(sample(), payload())
            self.assertEqual(record["revision"], 1)
            with self.assertRaises(RevisionConflict):
                store.save(sample(), payload(revision=0))
            reloaded = AnnotationStore(Path(directory))
            self.assertEqual(reloaded.get("s1")["annotation"]["transcript"], "使用 LoRA")
            self.assertEqual(reloaded.progress(["s1", "s2"])["reviewed"], 1)

    def test_validation_rules(self):
        with self.assertRaises(ValueError):
            validate_annotation(sample(), payload(start_ms=100500))
        with self.assertRaises(ValueError):
            validate_annotation(sample(), payload(transcript=""))
        edited = payload(decision="edit", start_ms=100500, end_ms=109500)
        self.assertEqual(validate_annotation(sample(), edited)["start_ms"], 100500)
        with self.assertRaises(ValueError):
            validate_annotation(sample(), payload(end_ms=121000))


if __name__ == "__main__":
    unittest.main()
