#!/usr/bin/env bash
set -euo pipefail
# shellcheck source=scripts/environment.sh
source "$(dirname "$0")/environment.sh"

"$QT_STORE_PYTHON" "$QT_STORE_ROOT/scripts/sdk.py" check
for tool in cmake ninja make perl tar lipo otool nm install_name_tool codesign; do
  command -v "$tool" >/dev/null || { echo "Missing host tool: $tool" >&2; exit 1; }
done

"$QT_STORE_PYTHON" - "$QT_STORE_ROOT/config/requirements-build.txt" <<'PY'
import importlib.metadata
import sys
for requirement in open(sys.argv[1]):
    name, expected = requirement.strip().split("==")
    actual = importlib.metadata.version(name)
    if actual != expected:
        raise SystemExit(f"Build tool version mismatch: {name}: {actual} != {expected}")
PY
echo "Host preflight passed: $(uname -m), Xcode $(config_value xcodeVersion), SDK $(config_value macosSdkVersion)"
