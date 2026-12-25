"""Load a fresh copy of the actual duplex smoke script for each caller."""
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def smoke_module():
    spec = importlib.util.spec_from_file_location(
        "omni_duplex_smoke", ROOT / "scripts/omni_duplex_smoke.py",
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module
