"""Optional numerical contracts. No external audio, downloaded weights or GPU required."""
from __future__ import annotations

import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

HAS_ARRAYS = importlib.util.find_spec("numpy") is not None
if HAS_ARRAYS:
    import numpy as np
    from interview_data_factory.noise_features import PackedLogMel, SAMPLES, features, packed_features
    from scripts.noise_lab_examples import (
        NOISE, WindowCounts, build, choose_threshold, counts, mix, noise_waveform, verify_batches,
    )


@unittest.skipUnless(HAS_ARRAYS, "Install NumPy to check the optional acoustic lab")
class NumericalTests(unittest.TestCase):
    def test_packed_matches_reference_across_noise_families(self):
        rng = np.random.default_rng(712)
        for kind in NOISE + ("interrupted", "bursts", "taps", "sweep"):
            wave = noise_waveform(kind, rng).astype(np.float32)
            self.assertEqual(wave.shape, (32000,))
            self.assertEqual(features(wave).shape, (40, 198))
            np.testing.assert_allclose(features(wave), packed_features(wave), atol=1e-5)
            np.testing.assert_allclose(features(wave), features(wave * .25), atol=1e-5)

    def test_rejects_invalid_windows_and_keeps_silence_finite(self):
        for extract in (features, packed_features, PackedLogMel()):
            for bad in (np.ones(19), np.zeros((2, SAMPLES)), np.full(SAMPLES, np.nan)):
                with self.assertRaises(ValueError):
                    extract(bad)
            self.assertTrue(np.isfinite(extract(np.zeros(SAMPLES))).all())

    def test_reused_workspace_keeps_previous_features_and_zero_padding_intact(self):
        extract = PackedLogMel()
        rng = np.random.default_rng(215)
        wave = rng.standard_normal(SAMPLES).astype(np.float32)
        first = extract(wave)
        saved = first.copy()
        with self.assertRaises(ValueError):
            extract(np.full(SAMPLES, np.nan))
        for other in (np.zeros_like(wave), wave[::-1], wave):
            current = extract(other)
            self.assertFalse(np.shares_memory(first, current))
            np.testing.assert_allclose(current, features(other), atol=1e-5)
            np.testing.assert_array_equal(current, packed_features(other))
            np.testing.assert_array_equal(first, saved)

    def test_rms_pair_and_snr_after_roundtrip(self):
        rng = np.random.default_rng(686)
        signal = rng.standard_normal(SAMPLES)
        noise = rng.standard_normal(SAMPLES)
        signal -= noise * (np.dot(noise, signal) / np.dot(noise, noise))
        for db in (-10, 0, 20):
            clip = mix(signal, noise, db, -25)
            self.assertLess(float(abs(clip).max()), 1.)
            self.assertAlmostEqual(np.sqrt(np.mean(clip**2)), 10 ** (-25 / 20), places=4)
            projection = signal * (np.dot(signal, clip) / np.dot(signal, signal))
            snr = 20 * np.log10(np.linalg.norm(projection) / np.linalg.norm(clip - projection))
            self.assertAlmostEqual(snr, db, delta=.1)
        with self.assertRaises(ValueError):
            mix(signal, noise * 0, 0, -25)

    def test_threshold_is_chosen_on_balanced_finite_development_scores(self):
        scores = np.array([-.91, -.8, -.6, .2], dtype=np.float32)
        labels = np.array([0, 0, 1, 1])
        threshold = choose_threshold(scores, labels)
        self.assertEqual(counts(scores, labels, threshold)["accuracy"], 1.)
        self.assertEqual(counts(scores, labels, 0.)["miss"], 1)
        with self.assertRaises(ValueError):
            choose_threshold(scores, labels * 0)
        with self.assertRaises(ValueError):
            counts(scores * np.nan, labels, 0.)

    def test_partial_batches_pool_integer_counts_and_validate_each_input(self):
        total = WindowCounts()
        with self.assertRaises(ValueError):
            total.report()
        total.add(np.array([0.]), np.array([0]), 0.)
        total.add(np.array([1., -1., -1., 0.]), np.array([1, 0, 1, 1]), 0.)
        expected = {"windows": 5, "high_noise": 3, "miss": 1, "false_alarm": 1, "accuracy": .6}
        self.assertEqual(total.report(), expected)
        for bad in (np.array([np.nan]), np.array([.1, .2]), np.array([])):
            with self.assertRaises(ValueError):
                total.add(bad, np.array([1]), 0.)
        self.assertEqual(total.report(), expected)

    def test_replay_is_lazy_and_keeps_every_feature_in_its_original_group(self):
        rng = np.random.default_rng(405)
        pcm = [rng.integers(-12000, 12000, SAMPLES + extra, dtype="<i2").tobytes()
               for extra in (0, 875, 2200)]
        sizes = {"matched": 24, "bursts": 6, "taps": 6, "sweep": 6, "clean": 1}
        with patch("scripts.noise_lab_examples.read_source", return_value=pcm):
            reference = build(Path("."), "verify", set(), extract=packed_features)
            with patch("scripts.noise_lab_examples.mix", wraps=mix) as blend:
                batches = verify_batches(Path("."), set(), extract=PackedLogMel())
                self.assertEqual(blend.call_count, 0)
                for index in range(len(pcm)):
                    for kind, size in sizes.items():
                        name, block = next(batches)
                        self.assertEqual(name, kind)
                        self.assertEqual(blend.call_count, (index + 1) * 42)
                        self.assertEqual(block.waves, [])
                        self.assertEqual(block.x.shape, (size, 40, 198))
                        selected = reference[kind].source == index
                        for field in ("x", "energy", "y", "source"):
                            np.testing.assert_array_equal(getattr(block, field), getattr(reference[kind], field)[selected])
                with self.assertRaises(StopIteration):
                    next(batches)

    def test_replacement_changes_one_quarter_of_windows_without_relabeling(self):
        wave = np.arange(SAMPLES + 1200, dtype="<i2").tobytes()
        with patch("scripts.noise_lab_examples.read_source", return_value=[wave]):
            base = build(Path("."), "train", set())["matched"]
            alt = build(Path("."), "train", set(), transients=True)["matched"]
            np.testing.assert_array_equal(base.y, alt.y)
            self.assertEqual(np.count_nonzero(np.any(base.x != alt.x, axis=(1, 2))), len(base.y) // 4)
            with self.assertRaises(ValueError):
                build(Path("."), "verify", set(), transients=True)

    @unittest.skipUnless(importlib.util.find_spec("onnxruntime"), "Install optional ONNX Runtime")
    def test_graph_digest_checked_before_load(self):
        from interview_data_factory.noise_runtime import frozen
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            report = {"fit_pcm_sha256": [f"{i:064x}" for i in range(80)], "protocol": "synthetic-noise-v1",
                      "threshold": 0., "energy_threshold": -10.,
                      "graphs": {"int8.onnx": {"sha256": "0" * 64}}}
            (root / "fit.json").write_text(json.dumps(report), encoding="utf-8")
            (root / "int8.onnx").write_bytes(b"not an accepted graph")
            with patch("onnxruntime.InferenceSession") as start, self.assertRaisesRegex(ValueError, "changed"):
                frozen(root, ("int8",))
            start.assert_not_called()


if __name__ == "__main__":
    unittest.main()
