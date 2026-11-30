"""PlatformIO entry point for target-local pinned driver adaptations."""
Import("env")
import sys
sys.path.insert(0, env.subst("$PROJECT_DIR"))
from driver_adaptations import install
install(env)
