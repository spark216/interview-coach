"""Generate a small, invented example for public tests without any local corpus."""
from __future__ import annotations

import argparse
import json
from pathlib import Path


def example_config() -> dict:
    contexts, terms, items = [], [], []
    for index, word in enumerate(("Git", "Redis", "Docker", "Whisper", "LoRA", "Kafka"), start=1):
        key = word.lower()
        terms.append({"id": key, "aliases": [word]})
        contexts.append({"id": key, "source_id": f"example-{index}",
                         "resume_text": f"在练习项目中试用 {word}。",
                         "question_text": "怎样验证这项改动？", "tracked_term_ids": [key]})
        for language, category, text in (
            ("en", "positive", f"I wrote a short test for {word} and checked its output before the next release."),
            ("mixed", "positive", f"我的练习项目使用了 {word}，我还写了一组自动化测试。"),
            ("zh", "unspoken_control", "我保留了每次测试的输出。"),
            ("en", "negation", f"I did not install {word} on the server."),
        ):
            items.append({"id": f"CTX{len(items)+1:02d}", "context_id": key, "language": language,
                          "slice": category, "text": text})
            if language == "mixed":
                items[-1]["parts"] = [["zh", "我的练习项目使用了"], ["en", word], ["zh", "，我还写了一组自动化测试。"]]
    for kind in ("silence", "noise_only"):
        items.append({"id": f"CTX{len(items)+1:02d}", "context_id": contexts[0]["id"],
                      "language": "none", "slice": "nonspeech", "text": "",
                      "audio_control": kind, "duration_s": 5})
    pool = ["SQLite", "Nginx", "RabbitMQ"]
    terms.extend({"id": "distractor_" + word.lower(), "aliases": [word]} for word in pool)
    return {"version": "synthetic-smoke-v1", "catalog_profile": "demo", "contexts": contexts, "terms": terms,
            "items": items, "distractor_pool": pool, "voices": {"en": "en-US", "zh": "zh-CN"}}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    output = parser.parse_args().output
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf-8") as handle:
        json.dump(example_config(), handle, ensure_ascii=False, indent=2)
        handle.write("\n")
