#!/usr/bin/env bash
set -euo pipefail
# shellcheck source=scripts/environment.sh
source "$(dirname "$0")/environment.sh"
sdk="${1:?Usage: smoke-test.sh /path/to/relocated/macos-store}"
sdk="$(cd "$sdk" && pwd)"
test_root="${RUNNER_TEMP:?RUNNER_TEMP is required}/qt-store-smoke"
mkdir -p "$test_root"
"$QT_STORE_PYTHON" "$QT_STORE_ROOT/scripts/sdk.py" audit "$sdk"
"$sdk/bin/qmake" -query QT_VERSION
[[ "$("$sdk/bin/qmake" -query QT_INSTALL_PREFIX)" == "$sdk" ]]
cmake -S "$QT_STORE_ROOT/scripts/smoke" -B "$test_root/build" -G Ninja \
  "${qt_store_cmake_args[@]}" "-DCMAKE_PREFIX_PATH=$sdk;$sdk/external" \
  "-DQt6_ROOT=$sdk" "-DQT_QMAKE_EXECUTABLE=$sdk/bin/qmake" \
  "-DCMAKE_OSX_ARCHITECTURES=$(uname -m)"
cmake --build "$test_root/build" --parallel "$QT_STORE_JOBS"
for backend in openssl securetransport; do
  QT_QPA_PLATFORM=offscreen QT_QUICK_BACKEND=software "$test_root/build/qt-store-smoke" "$backend"
done
