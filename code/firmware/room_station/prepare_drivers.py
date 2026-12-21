"""PlatformIO entry point for target-local pinned driver adaptations."""
import importlib.util
from pathlib import Path

Import("env")  # noqa: F821 — PlatformIO SCons injection


def _load_driver_adaptations(project_dir: Path):
    source = project_dir / "driver_adaptations.py"
    if not source.is_file():
        raise RuntimeError(f"Missing target-local driver_adaptations.py: {source}")
    spec = importlib.util.spec_from_file_location(
        "_desk_robot_room_driver_adaptations", source
    )
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Cannot load target-local driver_adaptations.py: {source}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    install = getattr(module, "install", None)
    if not callable(install):
        raise RuntimeError("target-local driver_adaptations.py lacks callable install(env)")
    return install


_load_driver_adaptations(Path(env.subst("$PROJECT_DIR")))(env)  # noqa: F821
