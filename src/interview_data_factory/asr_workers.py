"""Lazy local FunASR adapters and bounded, process-isolated workers (stdlib IPC)."""
from __future__ import annotations

import contextlib
import hashlib
import json
import importlib.metadata
import multiprocessing as mp
import os
import random
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .common import ensure_local_path, sha256_file, utc_now
from .funasr_baseline import DEFAULT_MODEL, _hotwords

SENSEVOICE_MODEL = "iic/SenseVoiceSmall"
HOTWORD_MODES = ("disabled", "legacy_10_literal", "terms_only")


class WorkerFailure(RuntimeError):
    def __init__(self, error_type: str):
        super().__init__("ASR worker failed")
        self.worker_error_type = error_type


@dataclass(frozen=True)
class ModelSpec:
    route: str
    model_id: str
    local_path: str
    device: str  # CPU, or physical GPU index/UUID as passed to nvidia-smi
    hotword_mode: str | None = None


def hotword_input(project: Path, mode: str) -> str:
    """Remove only the historical numeric markers; keep the same alias order."""
    if mode == "disabled":
        return ""
    if mode not in HOTWORD_MODES:
        raise ValueError("Unexpected hotword mode")
    legacy = _hotwords(project / "data", 10.0)
    if mode == "legacy_10_literal":
        return legacy
    tokens = legacy.split()
    if not tokens or len(tokens) % 2 or any(item != "10.0" for item in tokens[1::2]):
        raise ValueError("Expected alternating historical alias and 10.0 tokens")
    aliases = tokens[::2]
    if "10.0" in aliases or aliases[0].startswith("http") or aliases[-1].endswith(".txt"):
        raise ValueError("Expected a plain list in the SeACo inline parser branch")
    return " ".join(aliases)


def gpu_snapshot(device: str) -> dict[str, Any]:
    result = subprocess.run(["nvidia-smi", "-i", device,
        "--query-gpu=index,uuid,name,memory.total,memory.free,utilization.gpu",
        "--format=csv,noheader,nounits"], capture_output=True, text=True, check=True, timeout=15)
    fields = [v.strip() for v in result.stdout.strip().split(",")]
    if len(fields) != 6:
        raise RuntimeError("GPU selection must resolve to exactly one device")
    index, uuid, name, total, free, utilization = fields
    snapshot = {"created_at_utc": utc_now(), "gpu_index": int(index), "gpu_uuid": uuid,
        "gpu_name": name, "memory_total_mib": int(total), "memory_free_mib": int(free),
        "utilization_percent": int(utilization), "free_ratio": int(free) / int(total)}
    return snapshot


def check_gpu(device: str, log: Path, samples: int = 5, interval_s: float = 1,
              min_free_ratio: float = 0.4) -> dict[str, Any]:
    last = {}
    admitted = True
    for index in range(samples):
        last = gpu_snapshot(device)
        with log.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(last) + "\n")
        admitted &= last["free_ratio"] >= min_free_ratio
        if index < samples - 1:
            time.sleep(interval_s)
    if not admitted:
        raise RuntimeError(f"GPU admission rejected: less than {min_free_ratio:.0%} free memory")
    return last


@contextlib.contextmanager
def device_lease(path: Path):
    """OS releases the exclusive lease even if a worker crashes/is terminated."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as handle:
        if os.name == "nt":
            import msvcrt
            handle.seek(0)
            handle.write(b"0")
            handle.flush()
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            try:
                yield
            finally:
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            try:
                yield
            finally:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def model_identity(directory: Path) -> dict[str, str]:
    if not (directory / "model.pt").is_file():
        raise FileNotFoundError("Local FunASR snapshot must contain model.pt")
    tree = hashlib.sha256()
    for path in sorted(p for p in directory.rglob("*") if p.is_file() and "__pycache__" not in p.parts):
        path.resolve().relative_to(directory.resolve())
        tree.update(path.relative_to(directory).as_posix().encode())
        tree.update(sha256_file(path).encode())
    return {"weights_sha256": sha256_file(directory / "model.pt"), "snapshot_sha256": tree.hexdigest()}


def validate_server_environment(project: Path) -> None:
    if sys.platform == "linux":
        root = Path(os.getenv("INTERVIEW_ASR_PROJECT_ROOT", ""))
        prefix = Path(os.getenv("INTERVIEW_ASR_ENV_ROOT", ""))
        if not root.is_absolute() or project.resolve() != root.resolve():
            raise RuntimeError("Unexpected server project directory")
        if not prefix.is_absolute() or Path(sys.prefix).resolve() != prefix.resolve():
            raise RuntimeError("Set INTERVIEW_ASR_ENV_ROOT to the authorized Python environment")


def configure_determinism() -> None:
    # Set before any CUDA initialization; each model lives in its own locked worker.
    os.environ['CUBLAS_WORKSPACE_CONFIG'] = ':4096:8'
    import numpy as np
    import torch
    random.seed(0)
    np.random.seed(0)
    torch.manual_seed(0)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(0)
    torch.backends.cudnn.benchmark = False
    torch.backends.cudnn.deterministic = True
    torch.use_deterministic_algorithms(True)


class LocalFunASRAdapter:
    def __init__(self, project: Path, spec: ModelSpec):
        self.project, self.spec = project, spec
        self.model = None

    def load(self) -> None:
        if self.model is not None:
            return
        validate_server_environment(self.project)
        configure_determinism()
        snapshot = ensure_local_path(self.project, self.spec.local_path)
        self.identity = model_identity(snapshot)
        # All model assets must already exist in the explicit local snapshot.
        for key in ("HF_HUB_OFFLINE", "MODELSCOPE_OFFLINE", "HF_HUB_DISABLE_TELEMETRY"):
            os.environ[key] = "1"
        os.environ["HF_HOME"] = str(self.project / "models" / "huggingface")
        os.environ["MODELSCOPE_CACHE"] = str(self.project / "models" / "modelscope")
        os.environ["XDG_CACHE_HOME"] = str(self.project / ".runtime" / "cache")
        os.environ["TORCH_HOME"] = str(self.project / ".runtime" / "torch")
        from funasr import AutoModel
        self.model = AutoModel(model=str(snapshot), device="cpu" if self.spec.device == "cpu" else "cuda:0",
                               disable_update=True, trust_remote_code=False, hub="ms")
        self.environment = {"python": sys.version.split()[0], "python_prefix": sys.prefix,
            "funasr": importlib.metadata.version("funasr"), "torch": importlib.metadata.version("torch"),
            "device": self.spec.device}
        self.decoding: dict[str, Any] = {"batch_size": 1}
        self.hotword = ""
        self.hotword_sha256 = None
        self.hotword_mode = "disabled"
        if self.spec.route == "paraformer_hotword10":
            self.hotword_mode = self.spec.hotword_mode or "legacy_10_literal"
            self.hotword = hotword_input(self.project, self.hotword_mode)
            if self.hotword:
                self.hotword_sha256 = sha256_file(self.project / "terms" / "core_cs_ai_v1.json")
        elif self.spec.route == "sensevoice":
            self.decoding.update(language="auto", use_itn=True)
        else:
            raise ValueError("Unsupported route")

    def predict(self, path: Path) -> dict[str, Any]:
        cold = self.model is None
        started = time.perf_counter()
        self.load()
        configure_determinism()
        kwargs = {**self.decoding, "input": str(path), "cache": {}}
        if self.hotword:
            kwargs["hotword"] = self.hotword
        result = self.model.generate(**kwargs)
        if not isinstance(result, list) or len(result) != 1:
            raise RuntimeError("Expected exactly one ASR result per segment")
        raw = result[0].get("text", "")
        text = raw
        if self.spec.route == "sensevoice":
            from funasr.utils.postprocess_utils import rich_transcription_postprocess
            text = rich_transcription_postprocess(raw)
        return {"text": text, "raw_text": raw, "model_id": self.spec.model_id,
            "model_revision": self.identity["weights_sha256"], **self.identity,
            "decoding_config": {**self.decoding, "hotword_mode": self.hotword_mode,
                                "hotword_weight": None,
                                "hotword_sha256": self.hotword_sha256,
                                "hotword_input_sha256": hashlib.sha256(self.hotword.encode()).hexdigest(),
                                "seed": 0, "deterministic_algorithms": True},
            "confidence": None, "latency_s": time.perf_counter() - started, "cold_start": cold,
            "environment": self.environment}


def _worker_main(connection: Any, project: str, spec: ModelSpec) -> None:
    root = Path(project)
    runtime = root / ".runtime" / "asr_router"
    runtime.mkdir(parents=True, exist_ok=True)
    try:
        # No CUDA/FunASR import before physical device selection and admission.
        gpu = None if spec.device == "cpu" else check_gpu(spec.device, runtime / "gpu_admission.jsonl")
        if gpu:
            os.environ["CUDA_VISIBLE_DEVICES"] = gpu["gpu_uuid"]
        lease_name = gpu["gpu_uuid"] if gpu else spec.route + "-cpu"
        with device_lease(runtime / (lease_name + ".lock")):
            adapter = LocalFunASRAdapter(root, spec)
            while True:
                message = connection.recv()
                if message is None:
                    break
                try:
                    if gpu:
                        check_gpu(spec.device, runtime / "gpu_admission.jsonl", samples=1)
                    value = adapter.predict(ensure_local_path(root / "data", message))
                    connection.send({"ok": True, "value": value})
                except Exception as exc:
                    connection.send({"ok": False, "error_type": type(exc).__name__})
    except (EOFError, BrokenPipeError):
        pass
    except Exception as exc:
        with contextlib.suppress(BrokenPipeError, EOFError):
            connection.send({"ok": False, "error_type": type(exc).__name__})
    finally:
        connection.close()


class ProcessWorker:
    def __init__(self, project: Path, spec: ModelSpec, timeout_s: float = 180):
        self.project, self.spec, self.timeout_s = project.resolve(), spec, timeout_s
        self.process = self.connection = None
        self.lock = threading.Lock()

    def predict(self, path: Path) -> dict[str, Any]:
        with self.lock:
            if self.process is None:
                ctx = mp.get_context("spawn")
                parent, child = ctx.Pipe()
                self.connection = parent
                self.process = ctx.Process(target=_worker_main, args=(child, str(self.project), self.spec), daemon=True)
                self.process.start()
                child.close()
            try:
                self.connection.send(str(path))
                if not self.connection.poll(self.timeout_s):
                    raise TimeoutError("ASR worker timed out")
                response = self.connection.recv()
                if not response["ok"]:
                    raise WorkerFailure(response["error_type"])
                return response["value"]
            except (EOFError, BrokenPipeError, OSError, TimeoutError, RuntimeError):
                self.close()
                raise

    def close(self) -> None:
        if self.connection is not None:
            with contextlib.suppress(OSError, EOFError):
                self.connection.send(None)
        if self.process is not None:
            self.process.join(timeout=5)
            if self.process.is_alive():
                self.process.terminate()
                self.process.join(timeout=5)
            self.process.close()
        if self.connection is not None:
            self.connection.close()
        self.process = self.connection = None


def build_workers(project: Path, config: dict[str, Any]) -> dict[str, ProcessWorker]:
    specs = [ModelSpec(route=route, **value) for route, value in config["models"].items()]
    if {s.route for s in specs} != {"sensevoice", "paraformer_hotword10"}:
        raise ValueError("Configure exactly two model workers")
    if len({s.device for s in specs if s.device != "cpu"}) != sum(s.device != "cpu" for s in specs):
        raise ValueError("Use distinct GPUs for the two resident workers")
    expected = {"sensevoice": SENSEVOICE_MODEL, "paraformer_hotword10": DEFAULT_MODEL}
    for spec in specs:
        if spec.model_id != expected[spec.route]:
            raise ValueError("Unexpected model_id")
        if spec.hotword_mode is not None and (spec.route != "paraformer_hotword10" or spec.hotword_mode not in HOTWORD_MODES):
            raise ValueError("Hotword mode is only configurable for SeACo-Paraformer")
        ensure_local_path(project, spec.local_path)
    return {s.route: ProcessWorker(project, s, config.get("worker_timeout_s", 180)) for s in specs}
