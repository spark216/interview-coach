"""Read-only shared GPU leases for new, project-scoped server experiments.

This module intentionally imports no ML framework. Acquire the lease before
importing torch/CTranslate2, and release model references before leaving it.
The launcher must additionally enforce its subprocess timeout and verify that
the process no longer owns CUDA allocations after it exits.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import json
import math
import os
import re
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Iterator


AUTHORIZED_ROOT = Path(os.getenv("INTERVIEW_GPU_EXPERIMENT_ROOT", ""))
AUTHORIZED_PREFIX = Path(os.getenv("INTERVIEW_ASR_ENV_ROOT", ""))
LEGACY_PROJECT = AUTHORIZED_ROOT / "interview_asr"
SHARED_LOCK_ROOT = LEGACY_PROJECT / ".runtime" / "asr_router"
_STAGE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}\Z")
_UUID = re.compile(r"GPU-[A-Fa-f0-9-]{1,64}\Z")
_ENV_DIRS = {
    "HF_HOME": "huggingface", "HF_HUB_CACHE": "huggingface/hub", "HUGGINGFACE_HUB_CACHE": "huggingface/hub",
    "HF_DATASETS_CACHE": "huggingface/datasets", "MODELSCOPE_CACHE": "modelscope", "XDG_CACHE_HOME": "xdg",
    "TORCH_HOME": "torch", "CUDA_CACHE_PATH": "cuda", "TRITON_CACHE_DIR": "triton", "NUMBA_CACHE_DIR": "numba",
    "MPLCONFIGDIR": "matplotlib", "TMPDIR": "tmp", "TMP": "tmp", "TEMP": "tmp",
}


def _utc() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat()


def _runtime(runtime: Path | str, stage: str) -> Path:
    if sys.platform != "linux":
        raise RuntimeError("GPU experiments require the authorized Linux server")
    if not AUTHORIZED_ROOT.is_absolute() or not AUTHORIZED_PREFIX.is_absolute():
        raise RuntimeError("Set absolute INTERVIEW_GPU_EXPERIMENT_ROOT and INTERVIEW_ASR_ENV_ROOT paths")
    if Path(sys.prefix).resolve() != AUTHORIZED_PREFIX.resolve():
        raise RuntimeError("GPU experiments require the configured Python environment")
    root = AUTHORIZED_ROOT.resolve()
    target = Path(runtime).resolve(strict=True)
    if not target.is_dir() or target == root or root not in target.parents:
        raise ValueError("Runtime must be a new directory under the configured experiment root")
    old = LEGACY_PROJECT.resolve()
    if target == old or old in target.parents:
        raise ValueError("Do not write experiment artifacts in the legacy project")
    if not isinstance(stage, str) or not _STAGE.fullmatch(stage):
        raise ValueError("Stage must be a short filesystem-safe identifier")
    if "torch" in sys.modules:
        raise RuntimeError("Acquire the GPU lease before importing torch")
    return target


def _query(device: str | None = None) -> list[dict[str, Any]]:
    command = ["nvidia-smi"]
    if device is not None:
        if not _UUID.fullmatch(device):
            raise ValueError("Invalid GPU UUID")
        command.extend(["-i", device])
    command.extend(["--query-gpu=index,uuid,name,memory.total,memory.free,utilization.gpu", "--format=csv,noheader,nounits"])
    result = subprocess.run(command, capture_output=True, text=True, check=True, timeout=15)
    snapshots = []
    for row in result.stdout.splitlines():
        fields = [value.strip() for value in row.split(",")]
        if len(fields) != 6:
            raise RuntimeError("Invalid nvidia-smi response")
        index, uuid, name, total, free, utilization = fields
        total_mib, free_mib, utilization_percent = int(total), int(free), int(utilization)
        if (not _UUID.fullmatch(uuid) or total_mib <= 0 or not 0 <= free_mib <= total_mib
                or not 0 <= utilization_percent <= 100):
            raise RuntimeError("Invalid nvidia-smi values")
        snapshots.append({"created_at_utc": _utc(), "gpu_index": int(index), "gpu_uuid": uuid, "gpu_name": name,
                          "memory_total_mib": total_mib, "memory_free_mib": free_mib,
                          "utilization_percent": utilization_percent, "free_ratio": free_mib / total_mib})
    if not snapshots or (device is not None and (len(snapshots) != 1 or snapshots[0]["gpu_uuid"] != device)):
        raise RuntimeError("GPU query did not identify the requested device")
    return snapshots


def _headroom(snapshot: dict[str, Any], budget_mib: int, min_free_ratio: float) -> bool:
    return (snapshot["free_ratio"] >= min_free_ratio
            and snapshot["memory_free_mib"] - budget_mib >= math.ceil(snapshot["memory_total_mib"] * min_free_ratio))


def _open_shared_lock(uuid: str) -> int:
    if not _UUID.fullmatch(uuid):
        raise ValueError("Invalid GPU UUID")
    lock_root = SHARED_LOCK_ROOT.resolve(strict=True)
    lock_path = lock_root / (uuid + ".lock")
    # Do not create a missing lock or follow a final symlink into another file.
    if lock_path.resolve(strict=True).parent != lock_root:
        raise ValueError("Shared GPU lock escaped its existing directory")
    descriptor = os.open(str(lock_path), os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    try:
        import fcntl
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BaseException:
        os.close(descriptor)
        raise
    return descriptor


def _close_shared_lock(descriptor: int) -> None:
    # Closing releases flock even if the protected model raised an exception.
    os.close(descriptor)


def _write_json(path: Path, value: dict[str, Any]) -> None:
    with path.open("x", encoding="utf-8") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2, allow_nan=False)
        handle.write("\n")


@contextlib.contextmanager
def _deadline(seconds: float) -> Iterator[None]:
    if threading.current_thread() is not threading.main_thread():
        raise RuntimeError("GPU stages require a main-thread deadline")
    previous_timer = signal.getitimer(signal.ITIMER_REAL)
    if previous_timer[0] or previous_timer[1]:
        raise RuntimeError("An active process alarm conflicts with the GPU stage deadline")
    previous_handler = signal.getsignal(signal.SIGALRM)

    def exceeded(signum: int, frame: Any) -> None:
        raise TimeoutError("GPU stage exceeded its maximum one-hour execution window")

    signal.signal(signal.SIGALRM, exceeded)
    signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous_handler)


@contextlib.contextmanager
def gpu_lease(
    runtime: Path | str,
    stage: str,
    budget_mib: int = 6144,
    min_free_ratio: float = .30,
    *,
    max_stage_seconds: float = 3600,
) -> Iterator[dict[str, Any]]:
    """Admit a GPU only after five 2-second-spaced readings under its lock.

    Every reading must leave ``min_free_ratio`` of the entire GPU free *after*
    the requested model budget. A missing or occupied legacy shared lock skips
    that device; this function never creates or writes a legacy lock file.
    All new artifacts and ML caches are confined to the supplied runtime.
    """
    target = _runtime(runtime, stage)
    if isinstance(budget_mib, bool) or not isinstance(budget_mib, int) or not 1 <= budget_mib <= 131072:
        raise ValueError("Invalid model memory budget")
    if (isinstance(min_free_ratio, bool) or not isinstance(min_free_ratio, (int, float))
            or not math.isfinite(min_free_ratio) or not .30 <= min_free_ratio < 1):
        raise ValueError("Keep at least 30 percent GPU memory free")
    if (isinstance(max_stage_seconds, bool) or not isinstance(max_stage_seconds, (int, float))
            or not math.isfinite(max_stage_seconds) or not 0 < max_stage_seconds <= 3600):
        raise ValueError("A GPU stage must finish within one hour")
    log_path = target / (stage + "_gpu.jsonl")
    admission_path = target / (stage + "_admission.json")
    release_path = target / (stage + "_release.json")
    cache_path = target / (stage + "_cache")
    if any(path.exists() for path in (log_path, admission_path, release_path, cache_path)):
        raise FileExistsError("Use a new stage; experiment evidence must not be overwritten")
    descriptor = None
    admission: dict[str, Any] | None = None
    last_device = None
    skipped = []
    previous_env: dict[str, str | None] = {}
    previous_bytecode = sys.dont_write_bytecode
    started = time.monotonic()
    stage_outcome = "failed"
    stage_error_type = None
    with log_path.open("x", encoding="utf-8") as log:
        def record(value: dict[str, Any]) -> None:
            log.write(json.dumps(value, ensure_ascii=False, allow_nan=False) + "\n")
            log.flush()

        try:
            discovered = _query()
            candidates = sorted((s for s in discovered if _headroom(s, budget_mib, min_free_ratio)),
                                key=lambda s: (s["utilization_percent"], -s["memory_free_mib"], s["gpu_index"]))
            record({"phase": "selection", "devices": discovered, "eligible_devices": len(candidates)})
            for candidate in candidates:
                uuid = candidate["gpu_uuid"]
                try:
                    descriptor = _open_shared_lock(uuid)
                except (OSError, ValueError) as exc:
                    skipped.append({"gpu_uuid": uuid, "reason": "shared_lock_unavailable", "error_type": type(exc).__name__})
                    continue
                readings = []
                try:
                    for index in range(5):
                        reading = _query(uuid)[0]
                        passed = _headroom(reading, budget_mib, min_free_ratio)
                        readings.append(reading)
                        record({"phase": "admission", "reading": index + 1, "passed": passed,
                                "budget_mib": budget_mib, "min_free_ratio": min_free_ratio, **reading})
                        if index < 4:
                            time.sleep(2)
                    if all(_headroom(s, budget_mib, min_free_ratio) for s in readings):
                        last_device = uuid
                        admission = {**readings[-1], "status": "admitted", "stage": stage, "pid": os.getpid(),
                                     "runtime": str(target), "budget_mib": budget_mib, "min_free_ratio": min_free_ratio,
                                     "minimum_free_ratio": min(s["free_ratio"] for s in readings), "samples": 5,
                                     "sample_interval_s": 2, "readings": readings, "skipped_devices": skipped,
                                     "shared_lock_mode": "existing_read_only_flock_exclusive_nonblocking",
                                     "max_stage_seconds": max_stage_seconds, "admitted_at_utc": _utc()}
                        break
                    skipped.append({"gpu_uuid": uuid, "reason": "five_reading_admission_failed"})
                finally:
                    if admission is None:
                        _close_shared_lock(descriptor)
                        descriptor = None
            if admission is None:
                raise RuntimeError("No GPU has an existing available shared lock and five readings with required memory headroom")
            _write_json(admission_path, admission)
            cache_path.mkdir()
            changes = {name: str(cache_path / subdirectory) for name, subdirectory in _ENV_DIRS.items()}
            changes.update({"CUDA_VISIBLE_DEVICES": admission["gpu_uuid"], "PYTHONDONTWRITEBYTECODE": "1",
                            "HF_HUB_DISABLE_TELEMETRY": "1", "HF_HUB_OFFLINE": "1", "MODELSCOPE_OFFLINE": "1"})
            for name, value in changes.items():
                previous_env[name] = os.environ.get(name)
                os.environ[name] = value
            for directory in _ENV_DIRS.values():
                (cache_path / directory).mkdir(parents=True, exist_ok=True)
            sys.dont_write_bytecode = True
            remaining_seconds = max_stage_seconds - (time.monotonic() - started)
            if remaining_seconds <= 0:
                raise TimeoutError("GPU admission exhausted the stage execution window")
            with _deadline(remaining_seconds):
                yield admission
            stage_outcome = "completed"
        except BaseException as exc:
            stage_error_type = type(exc).__name__
            if not admission_path.exists():
                _write_json(admission_path, {"status": "rejected", "stage": stage, "pid": os.getpid(),
                                            "error_type": type(exc).__name__, "reason": str(exc),
                                            "budget_mib": budget_mib, "min_free_ratio": min_free_ratio,
                                            "skipped_devices": skipped, "created_at_utc": _utc()})
            raise
        finally:
            # Keep the shared lease while reading exit memory, then release it.
            try:
                if admission is not None:
                    release = {"stage": stage, "pid": os.getpid(), "gpu_uuid": last_device,
                               "elapsed_s": time.monotonic() - started, "created_at_utc": _utc(),
                               "stage_outcome": stage_outcome, "error_type": stage_error_type,
                               "pid_cuda_release_verified": False,
                               "release_verification": "launcher_must_check_after_model_process_exit"}
                    try:
                        release["gpu_snapshot"] = _query(last_device)[0]
                    except Exception as exc:
                        release["snapshot_error_type"] = type(exc).__name__
                    _write_json(release_path, release)
            finally:
                if descriptor is not None:
                    _close_shared_lock(descriptor)
                for name, value in previous_env.items():
                    if value is None:
                        os.environ.pop(name, None)
                    else:
                        os.environ[name] = value
                sys.dont_write_bytecode = previous_bytecode
