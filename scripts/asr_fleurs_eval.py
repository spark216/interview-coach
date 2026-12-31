"""Offline, aggregate-only CER for Google's FLEURS cmn_hans_cn test split."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import csv
from dataclasses import replace
from importlib.metadata import version
import io
from itertools import permutations
import json
import math
from pathlib import Path
import random
import statistics
import struct
import sys
import tarfile
import tempfile
import time
import unicodedata
import wave
from typing import Iterator

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

from interview_data_factory import local_sensevoice, local_whisper
from interview_data_factory.common import sha256_file
from interview_data_factory.evaluation import cluster_ratio_interval, edit_counts, sequence_levenshtein
from services.api.audio_segments import split_wav

TEST_SIZE = 945
SENTENCES = 349
REFERENCE_CHARS = 35_655
BOOTSTRAP_DRAWS = 10_000
TEST_DIGEST = {
    "test.tsv": "5734461648f816181d7dab5fc79204b18c4b9bc2cd5138225b25c72d18385d21",
    "test.tar.gz": "09d19ad18f5d7e91076880807e866cd16abd924c7052b55f71cdae91714fc166",
}


def normalize(text: str, converter) -> str:
    value = converter.convert(unicodedata.normalize("NFKC", text)).casefold()
    return "".join(c for c in value if c.isalnum())


def pcm16(data: bytes, frames: int) -> bytes:
    """Read only the pinned split's mono IEEE float WAV layout."""
    import numpy as np

    if not (data[:4] == b"RIFF" and data[8:16] == b"WAVEfmt " and len(data) == 58 + frames * 4
            and 0 < frames <= 40 * 16000 and data[50:54] == b"data"
            and struct.unpack_from("<HHIIHH", data, 20) == (3, 1, 16000, 64000, 4, 32)
            and struct.unpack_from("<I", data, 54)[0] == frames * 4):
        raise ValueError("Unexpected FLEURS WAV format or length")
    samples = np.frombuffer(data, dtype="<f4", offset=58)
    if not np.isfinite(samples).all():
        raise ValueError("Non-finite audio")
    audio = np.clip(np.rint(samples * 32768), -32768, 32767).astype("<i2")
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as out:
        out.setparams((1, 2, 16000, 0, "NONE", ""))
        out.writeframes(audio.tobytes())
    return buffer.getvalue()


def samples(folder: Path, limit: int) -> Iterator[tuple[str, bytes]]:
    for name, expected in TEST_DIGEST.items():
        if sha256_file(folder / name) != expected:
            raise ValueError(f"Expected the published cmn_hans_cn test split: {name}")
    with (folder / "test.tsv").open("r", encoding="utf-8-sig") as f:
        records = list(csv.reader(f, delimiter="\t", quoting=csv.QUOTE_NONE))
    by_file = {row[1]: (row[3], int(row[5])) for row in records}
    if len(records) != TEST_SIZE or len(by_file) != TEST_SIZE:
        raise ValueError("Duplicate or missing reference")
    count = 0
    with tarfile.open(folder / "test.tar.gz", "r|gz") as archive:
        for item in archive:
            if item.isdir():
                continue
            key = Path(item.name).name
            if not item.isfile() or item.size > 4_000_000 or key not in by_file:
                raise ValueError("Unexpected or repeated audio")
            reference, frames = by_file.pop(key)
            with archive.extractfile(item) as source:
                yield reference, pcm16(source.read(), frames)
            count += 1
            if count == limit and limit < TEST_SIZE:
                return
    if by_file:
        raise ValueError("Missing audio")


def load(name: str, path: Path | None, runtime: Path):
    if name == "sensevoice":
        decoder = local_sensevoice.load_decoder(path or local_sensevoice.DEFAULT_MODEL_DIR)
        return local_sensevoice.make_engine(runtime, decoder)
    gpu = name == "whisper-cuda"
    settings = local_whisper.DecodeSettings(device="cuda" if gpu else "cpu", precision="float16" if gpu else "int8",
                                             beam_size=5, speech_gate=True, reuse_encoder=gpu, reuse_frontend=gpu)
    decoder = local_whisper.load_decoder(path or local_whisper.DEFAULT_MODEL_DIR, settings)
    return local_whisper.make_engine(runtime, decoder)


def evaluate(engine, dataset, runtime: Path, converter) -> dict:
    samples_seen = chars = errors = failed = empty = exact = 0
    path = runtime / "clip.wav"
    for reference, audio in dataset:
        parts = []
        incomplete = False
        for index, part in enumerate(split_wav(audio)):
            path.write_bytes(part.wav_bytes)
            result = engine.transcribe(audio_path=path, segment_id=f"test-{samples_seen}-{index}")
            if result["status"] not in ("ok", "silence"):
                incomplete = True
            parts.append(result["text"] if result["status"] == "ok" else "")
        # The reference never enters the decoder. Keep failed and silent clips in the denominator.
        expected = normalize(reference, converter)
        if not expected:
            raise ValueError("Empty reference")
        actual = normalize(" ".join(parts), converter)
        count = sequence_levenshtein(list(expected), list(actual))
        samples_seen += 1
        chars += len(expected)
        errors += count
        exact += count == 0
        empty += not actual
        failed += incomplete
    if not chars:
        raise ValueError("Empty evaluation set")
    return {"samples": samples_seen, "reference_chars": chars, "errors": errors,
            "cer_percent": round(100 * errors / chars, 4), "exact": exact,
            "empty": empty, "with_failed_parts": failed}


def _orders(seed: int):
    """Balance first/middle/last positions in each block of six recordings."""
    rng = random.Random(seed)
    orders = list(permutations(local_whisper.AUDIO_FRONTENDS))
    while True:
        rng.shuffle(orders)
        yield from orders


def _timed_clip(engine, parts, path: Path, index: int):
    """Measure the recognition boundary. File staging and scoring stay outside."""
    elapsed = 0
    outputs = []
    for number, part in enumerate(parts):
        path.write_bytes(part.wav_bytes)
        segment = f"test-{index}-{number}"
        start = time.perf_counter_ns()
        result = engine.transcribe(audio_path=path, segment_id=segment)
        elapsed += time.perf_counter_ns() - start
        outputs.append(tuple(result[key] for key in (
            "status", "text", "raw_text", "context_decision", "language_guess", "rms", "audio_sha256")))
    return outputs, elapsed


def paired_frontends(engines: dict, dataset, runtime: Path, converter, *, seed: int,
                     draws: int = BOOTSTRAP_DRAWS, progress: bool = False) -> dict:
    """Compare frontends on identical audio. Only aggregate counters leave this function."""
    names = local_whisper.AUDIO_FRONTENDS
    if set(engines) != set(names):
        raise ValueError("Expected all three audio frontends")
    totals = {name: Counter() for name in names}
    times = {name: [] for name in names}
    groups = defaultdict(Counter)
    order = _orders(seed)
    path = runtime / "clip.wav"
    samples_seen = frames = segments = 0
    for index, (reference, audio) in enumerate(dataset):
        parts = list(split_wav(audio))
        if not parts:
            raise ValueError("Missing audio parts")
        with wave.open(io.BytesIO(audio), "rb") as source:
            frames += source.getnframes()
        if index == 0:
            for name in names:
                _timed_clip(engines[name], parts, path, index)
        results = {name: _timed_clip(engines[name], parts, path, index) for name in next(order)}
        expected = normalize(reference, converter)
        if not expected:
            raise ValueError("Empty reference")
        group = groups[expected]  # Multiple recordings of one sentence stay together.
        group["chars"] += len(expected)
        for name in names:
            outputs, elapsed = results[name]
            if elapsed <= 0:
                raise ValueError("Invalid timing")
            times[name].append(elapsed)
            failed = any(row[0] not in ("ok", "silence") for row in outputs)
            actual = normalize(" ".join(row[1] for row in outputs if row[0] == "ok"), converter)
            subs, dels, ins = edit_counts(list(expected), list(actual))
            errors = subs + dels + ins
            group[name + "_errors"] += errors
            group[name + "_ns"] += elapsed
            totals[name].update(substitutions=subs, deletions=dels, insertions=ins, errors=errors,
                                exact=int(errors == 0), empty=int(not actual), with_failed_parts=int(failed),
                                different_recordings=int(outputs != results["reference"][0]))
        samples_seen += 1
        segments += len(parts)
        if progress and samples_seen % 100 == 0:
            print(f"Paired recordings: {samples_seen}", file=sys.stderr, flush=True)
    if not samples_seen or not frames:
        raise ValueError("Empty evaluation set")
    chars = sum(group["chars"] for group in groups.values())
    audio_s = frames / 16000
    complete = samples_seen == TEST_SIZE
    if complete and (len(groups), chars) != (SENTENCES, REFERENCE_CHARS):
        raise ValueError("Unexpected normalized test split")
    report = {"protocol": "fleurs-cmn-frontend-v1", "samples": samples_seen, "segments": segments,
              "complete": complete, "audio_s": audio_s, "reference_chars": chars,
              "sentence_clusters": len(groups), "seed": seed, "bootstrap_draws": draws,
              "warmup_recordings_per_arm": 1, "arms": {}}
    for name in names:
        latencies = sorted(times[name])
        def interval(values):
            return cluster_ratio_interval(values, draws, seed)[0]
        total_ns = sum(latencies)
        report["arms"][name] = {
            **totals[name], "cer": totals[name]["errors"] / chars,
            "cer_ci95": interval([(g[name + "_errors"], g["chars"]) for g in groups.values()]),
            "cer_delta_ci95": interval([(g[name + "_errors"] - g["reference_errors"], g["chars"])
                                        for g in groups.values()]),
            "p50_ms": statistics.median(latencies) / 1e6,
            "p95_ms": latencies[math.ceil(.95 * len(latencies)) - 1] / 1e6,
            "total_s": total_ns / 1e9, "rtf": total_ns / 1e9 / audio_s,
            "time_reduction": 1 - total_ns / sum(times["reference"]),
            "time_reduction_ci95": interval([(g["reference_ns"] - g[name + "_ns"], g["reference_ns"])
                                              for g in groups.values()]),
        }
    arms = report["arms"]
    valid = all(not a["with_failed_parts"] and not a["different_recordings"] for a in arms.values())
    lower = arms["prefix"]["time_reduction_ci95"]
    report["outputs_match"] = valid
    report["passed"] = bool(complete and draws == BOOTSTRAP_DRAWS and valid and lower and lower[0] > 0
                            and arms["prefix"]["p95_ms"] <= arms["reference"]["p95_ms"])
    return report


def _paired_run(engine, dataset, runtime, converter, seed):
    # One set of weights. Each engine has the same decoder options apart from
    # PCM/VAD, and the encoder scope is always cleared after a request.
    original = engine.decoder
    engines = {}
    for name in local_whisper.AUDIO_FRONTENDS:
        decoder = local_whisper.FasterWhisperDecoder(
            original.model, original.revision, replace(original.settings, audio_frontend=name), original.encoder)
        engines[name] = local_whisper.make_engine(runtime, decoder)
    report = paired_frontends(engines, dataset, runtime, converter, seed=seed, progress=True)
    report["configs"] = {k: v.decoder.settings.describe() for k, v in engines.items()}
    report["packages"] = {name: version(name) for name in (
        "numpy", "faster-whisper", "ctranslate2", "onnxruntime", "opencc-python-reimplemented")}
    report["data_sha256"] = TEST_DIGEST
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path, help="Contains test.tsv and test.tar.gz")
    parser.add_argument("--engine", choices=("sensevoice", "whisper-cpu", "whisper-cuda"), required=True)
    parser.add_argument("--model-dir", type=Path)
    parser.add_argument("--limit", type=int, default=TEST_SIZE, help="Use a prefix for a smoke test only")
    parser.add_argument("--paired-frontend", action="store_true", help="Whisper scalar vs vectorized vs prefix")
    parser.add_argument("--seed", type=int, default=41, help="Balanced order and sentence bootstrap seed")
    parser.add_argument("--output", type=Path, help="New aggregate-only JSON report")
    args = parser.parse_args()
    if args.paired_frontend and args.engine == "sensevoice":
        parser.error("Paired frontend comparison requires Whisper")
    if args.output and args.output.exists():
        parser.error("Use a new report path")
    if not 1 <= args.limit <= TEST_SIZE:
        parser.error("limit must be between 1 and 945")
    from opencc import OpenCC

    with tempfile.TemporaryDirectory(prefix="lingxi-eval-") as temp:
        runtime = Path(temp)
        engine = load(args.engine, args.model_dir, runtime)
        dataset = samples(args.folder, args.limit)
        converter = OpenCC("t2s")
        metrics = (_paired_run(engine, dataset, runtime, converter, args.seed) if args.paired_frontend
                   else evaluate(engine, dataset, runtime, converter))
        if metrics["samples"] != args.limit:
            raise RuntimeError("Unexpected sample count")
        payload = json.dumps({"engine": args.engine, "revision": engine.decoder.revision,
                              "split": "cmn_hans_cn/test", "complete": args.limit == TEST_SIZE, **metrics},
                             allow_nan=False, indent=2)
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            with args.output.open("x", encoding="utf-8") as stream:
                stream.write(payload + "\n")
        print(payload)
        if args.paired_frontend:
            if not metrics["outputs_match"] or (args.limit == TEST_SIZE and not metrics["passed"]):
                raise SystemExit(1)
        elif metrics["with_failed_parts"]:
            raise SystemExit(1)


if __name__ == "__main__":
    main()
