"""Run the real procurement CLI without turning test previews into approval."""
import subprocess
import sys
from pathlib import Path

CODE = Path(__file__).resolve().parents[1]
SCRIPT = CODE / "scripts/procurement_release.py"


def run_procurement_cli(*args: str, cwd: Path = CODE) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        cwd=cwd, text=True, capture_output=True, check=False, timeout=20,
    )
