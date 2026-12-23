"""Create and verify a synthetic-only acoustic experiment from the demo lexicon."""
from __future__ import annotations

import argparse
import hashlib
import json
import random
import re
import wave
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
CATALOG = ROOT / "src/interview_data_factory/demo_catalog.json"
SPLITS = {"train": 32, "dev": 8, "eval": 12}
VOICES = {"train": {"en": "Zira", "zh": "Huihui"}, "dev": {"en": "Zira", "zh": "Huihui"},
          "eval": {"en": "David", "zh": "Kangkang"}, "verify": {"en": "David", "zh": "Yaoyao"}}
# Distinct sentence frames for each partition. An English word in a mixed
# utterance is synthesized separately by the corresponding English voice.
FRAMES = {
    "train": (("I made a small example for ", " and saved three results."),
              ("Our team tried ", " during a short demonstration."),
              ("这次练习我试用了", "，然后记录每次的处理时间。"),
              ("我写了一个简单的测试，比较使用", "前后的结果。")),
    "dev": (("I read the notes about ", " before running my own example."),
            ("We tested the new version of ", " on the same laptop."),
            ("我整理了", "的使用方法，准备在例会上演示。"),
            ("上周加入了", "，我还需要检查运行记录。")),
    "eval": (("The last part of my presentation explains ", " with a short example."),
             ("Could you explain where ", " fits in the design you described?"),
             ("如果把", "接入我们的实验，应该怎样做对照？"),
             ("我想先讲讲", "，再说明我遇到的两个问题。")),
}


def plans() -> dict[str, list[dict]]:
    catalog = json.loads(CATALOG.read_text(encoding="utf-8"))
    words = [entry["canonical"] for entry in catalog["terms"]]
    if (catalog["version"] != "public_demo_v1" or len(words) != sum(SPLITS.values())
            or len({word.casefold() for word in words}) != len(words)
            or any(not re.fullmatch(r"[A-Za-z0-9 -]{1,40}", word) for word in words)):
        raise ValueError("Expected the public demo catalog")
    random.Random(108).shuffle(words)
    result = {}
    for split, count in SPLITS.items():
        records = []
        for index in range(count):
            term = words.pop()
            for lang in ("en", "mixed"):
                before, after = FRAMES[split][index % 2 + (2 if lang == "mixed" else 0)]
                item = {"id": f"{split}-{index:02d}-{lang}", "language": lang, "text": before + term + after}
                if lang == "mixed":
                    item["parts"] = [["zh", before], ["en", term], ["zh", after]]
                records.append(item)
        result[split] = records
    # A later diagnostic set. Use another voice and no lexicon-derived terms.
    result["verify"] = []
    for topic in ("录音的开头", "窗口的长度", "输入的音量", "信号的波形", "房间的回声", "设备的位置"):
        for frame in ("换一台电脑之后，我们还要检查{}。", "能介绍一下你是怎样观察{}的吗？",
                      "做完第一轮实验，我发现{}发生了变化。", "下一次讨论时请先说明{}，然后再播放样例。"):
            result["verify"].append({"id": f"verify-{len(result['verify']):02d}-zh",
                                     "language": "zh", "text": frame.format(topic)})
    return result


def read_source(root: Path, split: str, seen: set[str]) -> list[bytes]:
    planned = {item["id"]: item for item in plans()[split]}
    directory = root / split
    records = (directory / "source.jsonl").read_text(encoding="utf-8-sig").splitlines()
    audio = {}
    for line in records:
        row = json.loads(line)
        key = row["id"]
        item = planned.get(key)
        if (not item or key in audio or row["split"] != "synthetic_dev" or row["voices"] != VOICES[split]
                or row["reference"] != item["text"] or row["language"] != item["language"]
                or row["engine"] != "Windows preinstalled SAPI" or row["file"] != f"{key}.wav"):
            raise ValueError("Unexpected synthetic ID, voice, source or split")
        path = directory / row["file"]
        if path.resolve() != path.absolute() or path.stat().st_size > 960_256:
            raise ValueError("Unexpected WAV path or size")
        if hashlib.sha256(path.read_bytes()).hexdigest() != row["sha256"]:
            raise ValueError("Synthetic WAV changed")
        with wave.open(str(path), "rb") as handle:
            n = handle.getnframes()
            if (handle.getparams()[:3] != (1, 2, 16_000) or handle.getcomptype() != "NONE"
                    or not 32_000 <= n <= 480_000):
                raise ValueError("Expected 2 to 30 seconds of 16 kHz mono PCM16")
            pcm = handle.readframes(n)
        sha = hashlib.sha256(pcm).hexdigest()
        if len(pcm) != 2 * n or sha in seen:
            raise ValueError("Empty, truncated or duplicated speech across the experiment")
        seen.add(sha)
        audio[key] = pcm
    if audio.keys() != planned.keys():
        raise ValueError("Incomplete speech set")
    return [audio[key] for key in sorted(audio)]


def prepare(directory: Path):
    directory.mkdir(parents=True, exist_ok=False)
    for key, items in plans().items():
        spec = {"items": items, "voices": VOICES[key]}
        with (directory / f"{key}.json").open("x", encoding="utf-8") as fp:
            json.dump(spec, fp, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    prepare(args.output)
