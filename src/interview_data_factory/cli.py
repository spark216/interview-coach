from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from .audio import run_extract
from .common import find_tool
from .evaluation import create_baseline_dataset, evaluate_predictions
from .funasr_baseline import DEFAULT_MODEL, run_funasr_baseline
from .gold import create_gold_sample
from .gold_export import export_gold
from .inventory import run_inventory
from .report import generate_report, validate_data
from .review_sample import create_review_sample
from .review_server import run_review_server
from .split import make_split, split_path
from .srt_report import generate_srt_report
from .subtitles import import_subtitles
from .teachers import compare_teachers
from .term_eval import create_term_dev_dataset
from .training_data import create_training_data
from .vad import run_vad, segments_path
from .whisper_baseline import run_whisper_baseline


def _json(value: Any) -> None:
    if isinstance(value, Path):
        value = str(value)
    print(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True))


def _root(value: str) -> Path:
    root = Path(value).resolve()
    if not root.is_dir():
        raise NotADirectoryError(root)
    return root


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Local-only interview video data factory")
    parser.add_argument("--root", default="data", help="Local data root; defaults to ./data")
    subparsers = parser.add_subparsers(dest="command", required=True)

    inventory = subparsers.add_parser("inventory", help="Hash and probe local videos")
    inventory.add_argument("--ffprobe", default=None)

    extract = subparsers.add_parser("extract", help="Preserve source audio and extract 16 kHz mono WAV")
    extract.add_argument("--ffmpeg", default=None)
    extract.add_argument("--workers", type=int, default=2)

    split = subparsers.add_parser("split", help="Create a deterministic whole-video split")
    split.add_argument("--seed", default="interview-data-v1")
    split.add_argument("--counts", type=int, nargs=3, metavar=("TRAIN", "DEV", "TEST"), default=None)
    split.add_argument("--freeze", action="store_true")

    vad = subparsers.add_parser("vad", help="Create review-required silence-based segment drafts")
    vad.add_argument("--ffmpeg", default=None)
    vad.add_argument("--noise-db", type=float, default=-35.0)
    vad.add_argument("--min-silence-s", type=float, default=0.5)
    vad.add_argument("--min-speech-s", type=float, default=0.5)
    vad.add_argument("--max-segment-s", type=float, default=20.0)

    compare = subparsers.add_parser("compare-teachers", help="Compare two local teacher JSONL files")
    compare.add_argument("--teacher-a", required=True, help="Local JSONL under the data root")
    compare.add_argument("--teacher-b", required=True, help="Local JSONL under the data root")
    compare.add_argument("--accept-threshold", type=float, default=None)

    subparsers.add_parser("import-srt", help="Import local SRT files as unverified silver transcripts")
    subparsers.add_parser("srt-report", help="Validate SRT candidates and regenerate the local report")

    baseline = subparsers.add_parser("baseline-dataset", help="Create fixed dev/test and stratified smoke evaluation sets")
    baseline.add_argument("--ffmpeg", default=None)
    baseline.add_argument("--per-video", type=int, default=8)

    term_dev = subparsers.add_parser("term-dev-dataset", help="Create a dev-only term-dense evaluation set")
    term_dev.add_argument("--ffmpeg", default=None)

    training_data = subparsers.add_parser("training-data", help="Create Paraformer train/dev JSONL and WAV clips")
    evaluate = subparsers.add_parser("evaluate", help="Evaluate local ASR predictions against a fixed manifest")
    evaluate.add_argument("--manifest", required=True)
    evaluate.add_argument("--predictions", required=True)
    evaluate.add_argument("--output", required=True)

    whisper = subparsers.add_parser("baseline-whisper", help="Run a local faster-whisper CPU baseline")
    whisper.add_argument("--manifest", default="manifests/baseline_smoke_silver_v1.jsonl")
    whisper.add_argument("--output", default="derived/evaluations/baseline_whisper_base_smoke_v1")
    whisper.add_argument("--model-size", choices=["tiny", "base", "small"], default="base")
    whisper.add_argument("--beam-size", type=int, default=5)
    whisper.add_argument("--language-mode", choices=["auto", "reference"], default="auto")
    whisper.add_argument("--allow-model-download", action="store_true")

    funasr = subparsers.add_parser("baseline-funasr", help="Run a local FunASR Paraformer GPU baseline")
    funasr.add_argument("--manifest", default="manifests/baseline_smoke_silver_v1.jsonl")
    funasr.add_argument("--output", default="derived/evaluations/baseline_paraformer_dev_v1")
    funasr.add_argument("--model-id", default=DEFAULT_MODEL)
    funasr.add_argument("--split", choices=["dev", "test", "all"], default="dev")
    funasr.add_argument("--hotword-weight", type=float, default=0.0)
    funasr.add_argument("--allow-model-download", action="store_true")

    review_sample = subparsers.add_parser("review-sample", help="Create stratified local review clips")
    review_sample.add_argument("--ffmpeg", default=None)
    review_sample.add_argument("--per-video", type=int, default=3)
    review_sample.add_argument("--seed", default="review-v1")

    gold_sample = subparsers.add_parser("gold-sample", help="Create 24 high-value dev gold candidates")
    gold_sample.add_argument("--per-video", type=int, default=6)

    gold_export = subparsers.add_parser("gold-export", help="Export qualified human-reviewed gold text")

    review = subparsers.add_parser("review", help="Start the loopback-only annotation workstation")
    review.add_argument("--host", default="127.0.0.1")
    review.add_argument("--port", type=int, default=8765)
    review.add_argument("--namespace", choices=["review_v1", "gold_v1"], default="review_v1")
    review.add_argument("--no-browser", action="store_true")

    all_command = subparsers.add_parser("all", help="Run inventory, extraction, draft split, VAD and reports")
    all_command.add_argument("--ffmpeg", default=None)
    all_command.add_argument("--ffprobe", default=None)
    all_command.add_argument("--workers", type=int, default=2)
    all_command.add_argument("--seed", default="interview-data-v1")

    subparsers.add_parser("report", help="Generate a local Markdown report")
    subparsers.add_parser("validate", help="Validate manifests and derived files")
    return parser


def main() -> None:
    args = build_parser().parse_args()
    root = _root(args.root)
    if args.command == "inventory":
        _json(run_inventory(root, args.ffprobe or find_tool("ffprobe")))
    elif args.command == "extract":
        _json(run_extract(root, args.ffmpeg or find_tool("ffmpeg"), workers=args.workers))
    elif args.command == "split":
        counts = tuple(args.counts) if args.counts else None
        _json(make_split(root, seed=args.seed, counts=counts, freeze=args.freeze))
    elif args.command == "vad":
        _json(
            run_vad(
                root,
                args.ffmpeg or find_tool("ffmpeg"),
                noise_db=args.noise_db,
                min_silence_s=args.min_silence_s,
                min_speech_s=args.min_speech_s,
                max_segment_s=args.max_segment_s,
            )
        )
    elif args.command == "compare-teachers":
        _json(compare_teachers(root, args.teacher_a, args.teacher_b, args.accept_threshold))
    elif args.command == "import-srt":
        _json(import_subtitles(root))
    elif args.command == "srt-report":
        _json(generate_srt_report(root))
    elif args.command == "baseline-dataset":
        _json(create_baseline_dataset(root, args.ffmpeg or find_tool("ffmpeg"), per_video=args.per_video))
    elif args.command == "term-dev-dataset":
        _json(create_term_dev_dataset(root, args.ffmpeg or find_tool("ffmpeg")))
    elif args.command == "training-data":
        _json(create_training_data(root))
    elif args.command == "evaluate":
        _json(evaluate_predictions(root, args.manifest, args.predictions, args.output))
    elif args.command == "baseline-whisper":
        _json(
            run_whisper_baseline(
                root,
                args.manifest,
                args.output,
                model_size=args.model_size,
                allow_model_download=args.allow_model_download,
                beam_size=args.beam_size,
                language_mode=args.language_mode,
            )
        )
    elif args.command == "baseline-funasr":
        _json(
            run_funasr_baseline(
                root,
                args.manifest,
                args.output,
                model_id=args.model_id,
                split=args.split,
                allow_model_download=args.allow_model_download,
                hotword_weight=args.hotword_weight,
            )
        )
    elif args.command == "review-sample":
        _json(create_review_sample(root, args.ffmpeg or find_tool("ffmpeg"), per_video=args.per_video, seed=args.seed))
    elif args.command == "gold-sample":
        _json(create_gold_sample(root, per_video=args.per_video))
    elif args.command == "gold-export":
        _json(export_gold(root))
    elif args.command == "review":
        run_review_server(root, host=args.host, port=args.port, open_browser=not args.no_browser, namespace=args.namespace)
    elif args.command == "report":
        _json(generate_report(root))
    elif args.command == "validate":
        result = validate_data(root)
        _json(result)
        if result["error_count"]:
            raise SystemExit(1)
    elif args.command == "all":
        ffmpeg = args.ffmpeg or find_tool("ffmpeg")
        ffprobe = args.ffprobe or find_tool("ffprobe")
        result: dict[str, Any] = {"inventory": run_inventory(root, ffprobe)}
        result["audio"] = run_extract(root, ffmpeg, workers=args.workers)
        if split_path(root).exists() or split_path(root, frozen=True).exists():
            result["split"] = "already exists; left unchanged"
        else:
            result["split"] = make_split(root, seed=args.seed)
        if segments_path(root).exists():
            result["vad"] = "already exists; left unchanged"
        else:
            result["vad"] = run_vad(root, ffmpeg)
        result["report"] = str(generate_report(root))
        result["validation"] = validate_data(root)
        _json(result)
        if result["validation"]["error_count"]:
            raise SystemExit(1)
