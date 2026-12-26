"""Optional loopback demonstration on the predeclared synthetic input only."""
from __future__ import annotations

import threading
import time
from pathlib import Path


class LabBusy(RuntimeError):
    pass


class LabUnavailable(RuntimeError):
    pass


def _evaluate(root: Path) -> dict:
    # Basic workbench installations do not need the optional ML dependencies.
    from interview_data_factory.noise_features import PackedLogMel
    from interview_data_factory.noise_runtime import frozen
    from scripts.noise_lab_data import read_source
    from scripts.noise_lab_examples import WindowCounts, verify_batches

    started = time.perf_counter()
    original, base = frozen(root / "seed1729", ("int8",))
    updated, augmented = frozen(root / "interrupted/seed1729", ("int8",))
    if (original.get("training_noise", "original") != "original" or updated["training_noise"] != "transients"
            or original["training"]["seed"] != 1729 or updated["training"]["seed"] != 1729
            or original["fit_pcm_sha256"] != updated["fit_pcm_sha256"]
            or original["energy_threshold"] != updated["energy_threshold"]):
        raise ValueError("Expected the paired primary experiment")
    source = root / "input"
    seen = set(updated["fit_pcm_sha256"])
    read_source(source, "eval", seen)
    sessions = {"original": (base["int8"], original["threshold"]),
                "transients": (augmented["int8"], updated["threshold"])}
    groups = {kind: {mode: WindowCounts() for mode in ("energy", *sessions)}
              for kind in ("matched", "bursts", "taps", "sweep", "clean")}
    for kind, batch in verify_batches(source, seen, extract=PackedLogMel()):
        stats = groups[kind]
        stats["energy"].add(batch.energy, batch.y, original["energy_threshold"])
        for mode, (session, threshold) in sessions.items():
            output = session.run(["logit"], {"logmel": batch.x})[0].reshape(-1)
            stats[mode].add(output, batch.y, threshold)
    result = {kind: {mode: value.report() for mode, value in stats.items()}
              for kind, stats in groups.items()}
    return {"protocol": "synthetic-noise-v1", "source_clips": 24, "seed": 1729,
            "precision": "int8", "groups": result,
            "elapsed_ms": round(1000 * (time.perf_counter() - started), 1)}


class NoiseLab:
    def __init__(self, directory: Path | None):
        self.root = directory
        self._slot = threading.BoundedSemaphore(1)

    def run(self) -> dict:
        if self.root is None:
            raise LabUnavailable
        if not self._slot.acquire(blocking=False):
            raise LabBusy
        try:
            return _evaluate(self.root)
        except Exception:
            # File names, paths, upstream diagnostics and graphs stay local.
            raise LabUnavailable from None
        finally:
            self._slot.release()
