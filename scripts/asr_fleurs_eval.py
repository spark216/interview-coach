"""Offline, aggregate-only CER for Google's FLEURS cmn_hans_cn test split."""
from __future__ import annotations

import argparse
import csv
import io
import json
from pathlib import Path
import struct
import sys
import tarfile
import tempfile
import unicodedata
import wave
from typing import Iterator

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

from interview_data_factory import local_sensevoice, local_whisper
from interview_data_factory.common import sha256_file
from interview_data_factory.evaluation import sequence_levenshtein
from services.api.audio_segments import split_wav

TEST_SIZE = 945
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


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path, help="Contains test.tsv and test.tar.gz")
    parser.add_argument("--engine", choices=("sensevoice", "whisper-cpu", "whisper-cuda"), required=True)
    parser.add_argument("--model-dir", type=Path)
    parser.add_argument("--limit", type=int, default=TEST_SIZE, help="Use a prefix for a smoke test only")
    args = parser.parse_args()
    if not 1 <= args.limit <= TEST_SIZE:
        parser.error("limit must be between 1 and 945")
    from opencc import OpenCC

    with tempfile.TemporaryDirectory(prefix="lingxi-eval-") as temp:
        runtime = Path(temp)
        engine = load(args.engine, args.model_dir, runtime)
        metrics = evaluate(engine, samples(args.folder, args.limit), runtime, OpenCC("t2s"))
        if metrics["samples"] != args.limit:
            raise RuntimeError("Unexpected sample count")
        print(json.dumps({"engine": args.engine, "revision": engine.decoder.revision,
                          "split": "cmn_hans_cn/test", "complete": args.limit == TEST_SIZE, **metrics}))
        if metrics["with_failed_parts"]:
            raise SystemExit(1)


if __name__ == "__main__":
    main()
