from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent / "vendor"))
sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from interview_data_factory.cli import main


if __name__ == "__main__":
    main()
