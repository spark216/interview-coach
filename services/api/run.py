from __future__ import annotations

import argparse
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
for path in (ROOT, ROOT / "src"):
    sys.path.insert(0, str(path))
if Path(sys.executable).resolve().parent == ROOT / ".tools" / "python311":
    sys.path.insert(0, str(ROOT / ".venv"))

import uvicorn  # noqa: E402

from services.api.main import create_app  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the loopback-only retest MVP API")
    parser.add_argument("--port", type=int, default=8767)
    args = parser.parse_args()
    uvicorn.run(create_app(), host="127.0.0.1", port=args.port, access_log=False)


if __name__ == "__main__":
    main()
