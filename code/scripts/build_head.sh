#!/usr/bin/env bash
set -euo pipefail
project_root="$(CDPATH= cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$project_root"
board=cores3
private=false
show_help=false
passthrough=()
while (($#)); do
  case "$1" in
    --board)
      if (($# < 2)); then echo "--board needs cores3, modular, sense or waveshare" >&2; exit 2; fi
      board="$2"; shift 2 ;;
    --private) private=true; shift ;;
    -h|--help) show_help=true; shift ;;
    --) shift; passthrough+=("$@"); break ;;
    *) passthrough+=("$1"); shift ;;
  esac
done
case "$board" in
  cores3) variant=desk-robot-core-s3; build_copy=xiaozhi ;;
  modular) variant=desk-robot-modular-s3; build_copy=xiaozhi-modular ;;
  sense) variant=desk-robot-sense-s3; build_copy=xiaozhi-sense ;;
  waveshare) variant=desk-robot-waveshare-s3-cam; build_copy=xiaozhi-waveshare ;;
  *) echo "Unknown board: $board (choose cores3, modular, sense or waveshare)" >&2; exit 2 ;;
esac
if $show_help; then
  printf '%s\n' \
    'Usage: bash scripts/build_head.sh [--board BOARD] [--private] [--] [BUILD_ARGS...]' \
    '  --board BOARD  cores3, modular, sense or waveshare (default: cores3).' \
    '                 Use --board sense for the selected XIAO head.' \
    '  --private      Use config.private.json for the selected board.' \
    '  -h, --help     Show this help without build setup.' \
    'Other arguments go to build.py. Use -- to end wrapper options.' \
    'For upstream help after SDK and lock checks: bash scripts/build_head.sh --board sense -- --help'
  exit 0
fi
build_root="firmware/head/build/$build_copy"
if [[ ! -f "$build_root/scripts/build.py" ]]; then
  echo "Missing $board build copy at code/$build_root. For prerequisites, see docs/guides/build.md#shared-head-build-environment." >&2
  exit 1
fi
# Resolve the same component versions as the verified project-local lock.
if [[ ! -f "$build_root/dependencies.lock" ]]; then
  cp firmware/head/dependencies.lock "$build_root/dependencies.lock"
fi
if ! cmp -s firmware/head/dependencies.lock "$build_root/dependencies.lock"; then
  echo "Build dependency lock differs from firmware/head/dependencies.lock; preserve it and prepare a fresh pinned build copy." >&2
  exit 1
fi
tools_root="$project_root/../.tools"
if [[ ! -f "$tools_root/esp-idf/export.sh" ]]; then
  tools_root="$project_root/.tools"
fi
if [[ ! -x "$tools_root/sdk-bootstrap/bin/python" || ! -f "$tools_root/esp-idf/export.sh" ]]; then
  echo "Project-local ESP-IDF/Python environment missing; see docs/guides/build.md." >&2
  exit 1
fi
# Check the SDK before its export script or build can run.
sdk_git() {
  local vars=()
  while IFS= read -r name; do
    [[ -n "$name" ]] && vars+=(-u "$name")
  done < <(git rev-parse --local-env-vars)
  env "${vars[@]}" git "$@"
}
sdk_real="$(cd "$tools_root/esp-idf" && pwd -P)"
if ! expected_idf="$("$tools_root/sdk-bootstrap/bin/python" -c 'import json; print(json.load(open("toolchain-lock.json"))["esp_idf"]["commit"])')" ||
   ! sdk_top="$(sdk_git -C "$sdk_real" rev-parse --show-toplevel)" ||
   [[ "$(cd "$sdk_top" && pwd -P)" != "$sdk_real" ]] ||
   ! actual_idf="$(sdk_git -C "$sdk_real" rev-parse HEAD)" ||
   [[ "$actual_idf" != "$expected_idf" ]]; then
  echo "ESP-IDF revision differs from toolchain-lock.json or cannot be verified; inspect the existing SDK checkout." >&2
  exit 1
fi
# A pinned commit does not account for edits to tracked SDK inputs.
if ! sdk_changes="$(sdk_git --no-optional-locks -C "$sdk_real" status \
        --porcelain=v1 --untracked-files=no --ignore-submodules=untracked)" ||
   [[ -n "$sdk_changes" ]]; then
  echo "ESP-IDF checkout is not verified clean. Preserve local changes and use a clean pinned checkout." >&2
  exit 1
fi
export IDF_TOOLS_PATH="$tools_root/idf-tools"
export PATH="$tools_root/sdk-bootstrap/bin:$PATH"
source "$tools_root/esp-idf/export.sh"
build_args=("desk-robot/$variant" --name "$variant" --language en-US)
if $private; then
  build_args+=(--config config.private.json --wake-word hiesp)
else
  if [[ "$board" == waveshare ]]; then
    build_args+=(--wake-word hiesp)
  else
    build_args+=(--wake-word disabled)
  fi
fi
python "$build_root/scripts/build.py" "${build_args[@]}" ${passthrough[@]+"${passthrough[@]}"}

if ! cmp -s firmware/head/dependencies.lock "$build_root/dependencies.lock"; then
  echo "Build dependency lock changed or went missing during the build; inspect it before using the output." >&2
  exit 1
fi
