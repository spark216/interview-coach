import contextlib
import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from interview_data_factory import context_gpu_lease as lease


def snapshot(uuid="GPU-bbb", index=1, free=24000, utilization=3):
    return {"created_at_utc": "fixture", "gpu_index": index, "gpu_uuid": uuid, "gpu_name": "fixture GPU",
            "memory_total_mib": 32768, "memory_free_mib": free,
            "free_ratio": free / 32768, "utilization_percent": utilization}


class ContextGPULeaseTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.root = self.base / "authorized"
        self.runtime = self.root / "new-experiment"
        self.old = self.root / "interview_asr"
        self.lock_root = self.old / ".runtime" / "asr_router"
        self.runtime.mkdir(parents=True)
        self.lock_root.mkdir(parents=True)
        self.prefix = self.base / "test_environment"
        self.stack = contextlib.ExitStack()
        for name, value in (("AUTHORIZED_ROOT", self.root), ("LEGACY_PROJECT", self.old),
                            ("SHARED_LOCK_ROOT", self.lock_root), ("AUTHORIZED_PREFIX", self.prefix)):
            self.stack.enter_context(patch.object(lease, name, value))
        self.stack.enter_context(patch.object(sys, "platform", "linux"))
        self.stack.enter_context(patch.object(sys, "prefix", str(self.prefix)))
        self.sleep = self.stack.enter_context(patch.object(lease.time, "sleep"))
        self.deadline = self.stack.enter_context(patch.object(lease, "_deadline", return_value=contextlib.nullcontext()))
        self.real_open_lock = lease._open_shared_lock
        self.open_lock = self.stack.enter_context(patch.object(lease, "_open_shared_lock", return_value=123))
        self.close_lock = self.stack.enter_context(patch.object(lease, "_close_shared_lock"))

    def tearDown(self):
        self.stack.close()
        self.temp.cleanup()

    def test_five_readings_low_utilization_selection_and_runtime_only_caches(self):
        old_cuda = os.environ.get("CUDA_VISIBLE_DEVICES")
        a, b = snapshot("GPU-aaa", 0, 26000, 20), snapshot()
        with patch.object(lease, "_query", side_effect=lambda device=None: [a, b] if device is None else [b]) as query:
            with lease.gpu_lease(self.runtime, "model") as admitted:
                self.assertEqual(admitted["samples"], 5)
                self.assertEqual(admitted["gpu_uuid"], "GPU-bbb")
                self.assertEqual(os.environ["CUDA_VISIBLE_DEVICES"], "GPU-bbb")
                # A Windows runner may supply TEMP using an 8.3 alias. Compare
                # existing directories in the same canonical namespace.
                runtime = self.runtime.resolve(strict=True)
                for name, subdir in lease._ENV_DIRS.items():
                    with self.subTest(cache=name):
                        actual = Path(os.environ[name]).resolve(strict=True)
                        self.assertTrue(actual.is_relative_to(runtime))
                        self.assertEqual(actual, runtime / "model_cache" / subdir)
                self.assertTrue(sys.dont_write_bytecode)
            self.assertEqual(query.call_count, 7)  # discovery, five admission checks, exit snapshot
        self.open_lock.assert_called_once_with("GPU-bbb")
        self.close_lock.assert_called_once_with(123)
        self.assertEqual(self.sleep.call_args_list, [((2,),)] * 4)
        self.assertEqual(os.environ.get("CUDA_VISIBLE_DEVICES"), old_cuda)
        rows = [json.loads(line) for line in (self.runtime / "model_gpu.jsonl").read_text().splitlines()]
        self.assertEqual(sum(row["phase"] == "admission" for row in rows), 5)
        release = json.loads((self.runtime / "model_release.json").read_text())
        self.assertEqual(release["stage_outcome"], "completed")
        self.assertFalse(release["pid_cuda_release_verified"])
        self.assertEqual(list(self.lock_root.iterdir()), [])

    def test_busy_gpu_never_opens_lock_or_changes_cuda(self):
        old_cuda = os.environ.get("CUDA_VISIBLE_DEVICES")
        with patch.object(lease, "_query", return_value=[snapshot(free=5000)]) as query:
            with self.assertRaises(RuntimeError), lease.gpu_lease(self.runtime, "busy"):
                self.fail("A busy card must not be admitted")
        self.assertEqual(query.call_count, 1)
        self.open_lock.assert_not_called()
        self.assertEqual(os.environ.get("CUDA_VISIBLE_DEVICES"), old_cuda)
        self.assertFalse((self.runtime / "busy_cache").exists())
        self.assertEqual(json.loads((self.runtime / "busy_admission.json").read_text())["status"], "rejected")

    def test_one_failed_headroom_reading_rejects_after_five_and_releases_lock(self):
        good, poor = snapshot(), snapshot(free=13000)
        with patch.object(lease, "_query", side_effect=[[good], [good], [good], [poor], [good], [good]]):
            with self.assertRaises(RuntimeError), lease.gpu_lease(self.runtime, "headroom"):
                self.fail("The model budget would violate the reserved 30 percent")
        rows = [json.loads(line) for line in (self.runtime / "headroom_gpu.jsonl").read_text().splitlines()]
        readings = [r for r in rows if r["phase"] == "admission"]
        self.assertEqual(len(readings), 5)
        self.assertFalse(readings[2]["passed"])
        self.assertGreater(readings[2]["free_ratio"], .30)
        self.close_lock.assert_called_once_with(123)

    def test_missing_or_conflicting_existing_lock_does_not_create_one(self):
        self.open_lock.side_effect = FileNotFoundError("fixture missing shared lock")
        with patch.object(lease, "_query", return_value=[snapshot()]):
            with self.assertRaises(RuntimeError), lease.gpu_lease(self.runtime, "missing"):
                self.fail("A missing shared lock is a blocker")
        self.close_lock.assert_not_called()
        self.assertEqual(list(self.lock_root.iterdir()), [])
        metadata = json.loads((self.runtime / "missing_admission.json").read_text())
        self.assertEqual(metadata["skipped_devices"][0]["reason"], "shared_lock_unavailable")

    def test_lock_conflict_skips_to_another_eligible_card(self):
        a, b = snapshot("GPU-aaa", 0, 25000, 0), snapshot()
        self.open_lock.side_effect = [BlockingIOError("fixture locked"), 124]
        with patch.object(lease, "_query", side_effect=lambda device=None: [a, b] if device is None else [b]):
            with lease.gpu_lease(self.runtime, "conflict") as admitted:
                self.assertEqual(admitted["gpu_uuid"], "GPU-bbb")
                self.assertEqual(admitted["skipped_devices"][0]["error_type"], "BlockingIOError")
        self.close_lock.assert_called_once_with(124)

    def test_environment_path_torch_and_stage_guards_run_before_queries(self):
        with patch.object(lease, "_query") as query:
            with patch.object(sys, "platform", "win32"), self.assertRaises(RuntimeError), lease.gpu_lease(self.runtime, "wrong_os"):
                pass
            with patch.object(sys, "prefix", str(self.base / "wrong")), self.assertRaises(RuntimeError), lease.gpu_lease(self.runtime, "wrong_env"):
                pass
            for target in (self.base, self.root, self.old, self.lock_root):
                with self.subTest(target=target), self.assertRaises(ValueError), lease.gpu_lease(target, "wrong_root"):
                    pass
            with patch.dict(sys.modules, {"torch": types.SimpleNamespace()}), self.assertRaises(RuntimeError), lease.gpu_lease(self.runtime, "torch_loaded"):
                pass
            for kwargs in ({"budget_mib": 0}, {"min_free_ratio": .29}, {"max_stage_seconds": 3601}):
                with self.subTest(kwargs=kwargs), self.assertRaises(ValueError), lease.gpu_lease(self.runtime, "invalid", **kwargs):
                    pass
            with self.assertRaises(ValueError), lease.gpu_lease(self.runtime, "../escape"):
                pass
            query.assert_not_called()
        self.assertEqual(list(self.runtime.iterdir()), [])

    def test_body_error_releases_lock_restores_environment_and_preserves_evidence(self):
        previous = os.environ.get("CUDA_VISIBLE_DEVICES")
        with patch.object(lease, "_query", return_value=[snapshot()]):
            with self.assertRaisesRegex(ValueError, "model failure"), lease.gpu_lease(self.runtime, "failed"):
                raise ValueError("model failure")
            with self.assertRaises(FileExistsError), lease.gpu_lease(self.runtime, "failed"):
                pass
        self.close_lock.assert_called_once_with(123)
        self.assertEqual(os.environ.get("CUDA_VISIBLE_DEVICES"), previous)
        release = json.loads((self.runtime / "failed_release.json").read_text())
        self.assertEqual(release["stage_outcome"], "failed")
        self.assertEqual(release["error_type"], "ValueError")

    def test_shared_lock_is_opened_read_only_without_creation(self):
        path = self.lock_root / "GPU-bbb.lock"
        path.write_bytes(b"existing lease")
        fake_fcntl = types.SimpleNamespace(LOCK_EX=2, LOCK_NB=4, flock=MagicMock())
        real_open = os.open
        with patch.dict(sys.modules, {"fcntl": fake_fcntl}), patch.object(lease.os, "open", wraps=real_open) as opened:
            descriptor = self.real_open_lock("GPU-bbb")
            os.close(descriptor)
        self.assertEqual(opened.call_args.args[1] & (os.O_CREAT | os.O_WRONLY | os.O_RDWR), 0)
        fake_fcntl.flock.assert_called_once_with(descriptor, 6)
        self.assertEqual(path.read_bytes(), b"existing lease")


if __name__ == "__main__":
    unittest.main()
