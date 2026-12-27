"""Create a local workbench ZIP using an explicit source allowlist."""
from __future__ import annotations

import argparse
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile


ROOT = Path(__file__).resolve().parents[1]
FILES = (
    "docs/33-resume-context-asr.md",
    "docs/34-context-asr-portfolio.md",
    "docs/35-local-whisper.md",
    "docs/36-asr-performance.md",
    "docs/37-asr-serving.md",
    "docs/38-noise-lab.md",
    "docs/screenshots/dual-asr.png",
    "docs/screenshots/evidence.png",
    "docs/screenshots/review.png",
    "docs/screenshots/revisit.png",
    "docs/screenshots/terms.png",
    "scripts/asr_context_audio.py",
    "scripts/asr_context_eval.py",
    "scripts/asr_context_plan.py",
    "src/interview_data_factory/demo_catalog.json",
    ".github/workflows/workbench.yml",
    ".gitignore",
    "apps/web/index.html",
    "apps/web/package-lock.json",
    "apps/web/package.json",
    "apps/web/scripts/dev.mjs",
    "apps/web/tsconfig.json",
    "apps/web/vite.config.ts",
    "docs/31-portfolio-brief.md",
    "run_tests.py",
    "scripts/asr_api_demo.py",
    "scripts/asr_fixture_service.py",
    "scripts/asr_whisper_service.py",
    "scripts/asr_sensevoice_service.py",
    "scripts/asr_fleurs_eval.py",
    "scripts/asr_whisper_eval.py",
    "scripts/asr_compare_runs.py",
    "scripts/asr_service_bench.py",
    "scripts/bench_noise_frontend.py",
    "scripts/eval_noise_lab.py",
    "scripts/noise_lab_data.py",
    "scripts/noise_lab_examples.py",
    "scripts/train_noise_lab.py",
    "scripts/synthetic_context_config.py",
    "scripts/make_asr_stress_speech.ps1",
    "services/api/requirements.asr.txt",
    "services/api/requirements.sensevoice.txt",
    "services/api/requirements.noise.txt",
    "scripts/project_follow_up_service.py",
    "scripts/question_audio_service.py",
    "scripts/summarize_voice_timings.py",
    "scripts/export_workbench.py",
    "services/__init__.py",
    "services/api/requirements.lock.txt",
    "services/api/requirements.txt",
    "services/api/seed/demo.json",
)
SOURCE_GLOBS = (
    "apps/web/src/**/*.ts",
    "apps/web/src/**/*.tsx",
    "apps/web/src/**/*.css",
    "apps/web/tests/browser/*.cjs",
    "services/api/*.py",
    "src/interview_data_factory/**/*.py",
    "src/interview_data_factory/static/review.html",
    "src/interview_data_factory/static/review.css",
    "src/interview_data_factory/static/review.js",
    "tests/test_*.py",
)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    paths = {ROOT / name for name in FILES}
    for pattern in SOURCE_GLOBS:
        paths.update(ROOT.glob(pattern))
    quick_start = ROOT / "docs/quick-start.md"
    sources = [(path, path.relative_to(ROOT).as_posix()) for path in sorted(paths)]
    sources.append((quick_start, "docs/quick-start.md"))
    for path, _ in sources:
        if not path.is_file() or not path.resolve().is_relative_to(ROOT):
            raise ValueError(f"Missing or external source: {path.relative_to(ROOT)}")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(args.output, mode="x", compression=ZIP_DEFLATED) as archive:
        guide = quick_start.read_text(encoding="utf-8")
        archive.writestr("README.md", guide.replace("](../services/", "](services/")
                         .replace("](screenshots/", "](docs/screenshots/")
                         .replace("](../scripts/", "](scripts/")
                         .replace("](../src/", "](src/")
                         .replace("](35-local-whisper.md", "](docs/35-local-whisper.md")
                         .replace("](36-asr-performance.md", "](docs/36-asr-performance.md")
                         .replace("](37-asr-serving.md", "](docs/37-asr-serving.md")
                         .replace("](38-noise-lab.md", "](docs/38-noise-lab.md"))
        for path, name in sources:
            archive.write(path, name)
    print(f"Wrote {len(sources) + 1} entries to {args.output}")


if __name__ == "__main__":
    main()
