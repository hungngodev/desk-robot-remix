#!/bin/sh
# Execute from the repository code directory; install locked dev+lab separately.
set -eu
src=$(pwd -P)
fixture_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P)
test -f "$src/pyproject.toml"
test -x "$src/.venv/bin/python"
test "$#" -eq 1 || { echo "Usage: sh tests/round12/run_w4.sh NEW_OUTPUT_DIRECTORY"; exit 2; }
mkdir -p "$1"
out=$(CDPATH= cd -- "$1" && pwd -P)
mkdir -p "$out/home" "$out/tmp"
export HOME="$out/home" TMPDIR="$out/tmp" PYTHONPATH=tests:laptop/src:scripts
export PYTHONDONTWRITEBYTECODE=1 PYTEST_DISABLE_PLUGIN_AUTOLOAD=1
export MUJOCO_GL=egl LIBGL_ALWAYS_SOFTWARE=1 LP_NUM_THREADS=2 MESA_SHADER_CACHE_DISABLE=1
export W4_WHEEL_HOST="$out/wheel_host"
unset HTTP_PROXY HTTPS_PROXY ALL_PROXY http_proxy https_proxy all_proxy
g++ -std=c++11 -O1 -Wall -Wextra -Wpedantic -Werror \
  -I"$src/firmware/body/lib/StepperDrive" \
  -I"$src/firmware/body/lib/BodyControl" \
  -I"$src/firmware/body/lib/AccessorySensors" \
  "$fixture_dir/wheel_host.cpp" "$src/firmware/body/lib/StepperDrive/StepperDrive.cpp" \
  -o "$W4_WHEEL_HOST"
(
    for pair in "-40 40" "40 -40" "20 40" "40 20" "40 40" "-40 -40"; do
      printf 'HOST %s ' "$pair"
      "$W4_WHEEL_HOST" $pair 4500
    done
    "$W4_WHEEL_HOST" -40 40 4500 wrong
) > "$out/host.log"
cat "$out/host.log"
turn_status=0
boundary_status=0
.venv/bin/python -m pytest -c pyproject.toml -p pytest_asyncio.plugin -p no:cacheprovider \
    --basetemp="$out/tmp/turn" -q -s --tb=short "$fixture_dir/wheel_parity.py" \
    > "$out/turn.log" 2>&1 || turn_status=$?
.venv/bin/python -m pytest -c pyproject.toml -p pytest_asyncio.plugin -p no:cacheprovider \
    --basetemp="$out/tmp/boundaries" -q -s --tb=short "$fixture_dir/sensor_boundaries.py" \
    > "$out/boundaries.log" 2>&1 || boundary_status=$?
cat "$out/turn.log" "$out/boundaries.log"
printf 'Exit statuses: turn=%s boundaries=%s\n' "$turn_status" "$boundary_status"
test "$turn_status" -eq 0 && test "$boundary_status" -eq 0
