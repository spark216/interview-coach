"""Create a local workbench ZIP using an explicit source allowlist."""
from __future__ import annotations

import argparse
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile


ROOT = Path(__file__).resolve().parents[1]
FILES = (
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
    "data_factory.py",
    "pyproject.toml",
    "scripts/asr_api_demo.py",
    "scripts/asr_fixture_service.py",
    "scripts/asr_whisper_service.py",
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
    "src/interview_data_factory/static/*.*",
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
    sources.extend([(ROOT / "README.md", "README.md"), (quick_start, "docs/quick-start.md")])
    for path, _ in sources:
        if not path.is_file() or not path.resolve().is_relative_to(ROOT):
            raise ValueError(f"Missing or external source: {path.relative_to(ROOT)}")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(args.output, mode="x", compression=ZIP_DEFLATED) as archive:
        for path, name in sources:
            archive.write(path, name)
    print(f"Wrote {len(sources)} entries to {args.output}")


if __name__ == "__main__":
    main()
