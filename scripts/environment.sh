#!/usr/bin/env bash
# Source this file in build steps; do not modify the machine's selected Xcode.
set -euo pipefail
QT_STORE_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
QT_STORE_WORK="$QT_STORE_ROOT/work"
QT_STORE_PREFIX="$QT_STORE_WORK/sdk/macos-store"
QT_STORE_PYTHON="${QT_STORE_PYTHON:-$(command -v python3)}"
export QT_STORE_ROOT QT_STORE_WORK QT_STORE_PREFIX QT_STORE_PYTHON

config_value() {
  "$QT_STORE_PYTHON" -c 'import json,sys; print(json.load(open(sys.argv[1]))[sys.argv[2]])' \
    "$QT_STORE_ROOT/config/build.json" "$1"
}

dependency_target() {
  "$QT_STORE_PYTHON" -c 'import json,sys; print(json.load(open(sys.argv[1]))["dependencyTargets"][sys.argv[2]])' \
    "$QT_STORE_ROOT/config/build.json" "$1"
}

[[ "$(uname -s)" == Darwin ]] || { echo 'A macOS runner is required.' >&2; exit 1; }
if [[ -n "${QT_STORE_EXPECTED_ARCH:-}" && "$(uname -m)" != "$QT_STORE_EXPECTED_ARCH" ]]; then
  echo "Runner architecture mismatch: expected $QT_STORE_EXPECTED_ARCH, got $(uname -m)" >&2
  exit 1
fi
DEVELOPER_DIR="/Applications/Xcode_$(config_value xcodeVersion).app/Contents/Developer"
export DEVELOPER_DIR
[[ -d "$DEVELOPER_DIR" ]] || { echo "Pinned Xcode is unavailable: $DEVELOPER_DIR" >&2; exit 1; }
actual_xcode="$(xcodebuild -version)"
actual_build="${actual_xcode##*$'\n'}"
actual_xcode="${actual_xcode%%$'\n'*}"
actual_sdk="$(xcrun --sdk macosx --show-sdk-version)"
[[ "$actual_xcode" == "Xcode 16" ]] && actual_xcode="Xcode 16.0"
if [[ "$actual_xcode" != "Xcode $(config_value xcodeVersion)" || "$actual_build" != "Build version 16A242d" ||
      "$actual_sdk" != "$(config_value macosSdkVersion)" ]]; then
  echo "Pinned toolchain mismatch: $actual_xcode ($actual_build), macOS SDK $actual_sdk" >&2
  exit 1
fi

# Keep build tools, but do not expose Homebrew headers, libraries, Qt or pkg-config.
export PATH="$QT_STORE_WORK/tools/bin:$DEVELOPER_DIR/Toolchains/XcodeDefault.xctoolchain/usr/bin:/usr/bin:/bin:/usr/sbin:/sbin"
unset QTDIR QT_PLUGIN_PATH QML_IMPORT_PATH QML2_IMPORT_PATH QT_QPA_PLATFORM_PLUGIN_PATH
unset QT_HOST_PATH QT_HOST_PATH_CMAKE_DIR QT_ADDITIONAL_PACKAGES_PREFIX_PATH QT_ADDITIONAL_HOST_PACKAGES_PREFIX_PATH
unset CMAKE_PREFIX_PATH CMAKE_MODULE_PATH CMAKE_TOOLCHAIN_FILE Qt6_DIR Qt6_ROOT
unset CPATH C_INCLUDE_PATH CPLUS_INCLUDE_PATH OBJC_INCLUDE_PATH LIBRARY_PATH
unset DYLD_LIBRARY_PATH DYLD_FRAMEWORK_PATH DYLD_FALLBACK_LIBRARY_PATH
unset CFLAGS CXXFLAGS CPPFLAGS LDFLAGS CC CXX SDKROOT VCPKG_ROOT VCPKG_DEFAULT_TRIPLET
unset PKG_CONFIG PKG_CONFIG_SYSROOT_DIR
SDKROOT="$(xcrun --sdk macosx --show-sdk-path)"
MACOSX_DEPLOYMENT_TARGET="$(config_value minimumSystemVersion)"
CC="$(xcrun -f clang)"
CXX="$(xcrun -f clang++)"
export SDKROOT MACOSX_DEPLOYMENT_TARGET CC CXX
export PKG_CONFIG_PATH='' PKG_CONFIG_LIBDIR="$QT_STORE_WORK/sdk/inputs/ffmpeg/lib/pkgconfig"
QT_STORE_JOBS="$(sysctl -n hw.ncpu)"
export QT_STORE_JOBS
mkdir -p "$QT_STORE_WORK/logs" "$QT_STORE_PREFIX/metadata/environment"

# Used by the scripts that source this environment.
# shellcheck disable=SC2034
qt_store_cmake_args=(
  -G Ninja
  "-DCMAKE_MAKE_PROGRAM=$QT_STORE_WORK/tools/bin/ninja"
  "-DCMAKE_C_COMPILER=$CC" "-DCMAKE_CXX_COMPILER=$CXX"
  "-DPython3_EXECUTABLE=$QT_STORE_PYTHON"
  "-DCMAKE_OSX_SYSROOT=$SDKROOT"
  "-DCMAKE_OSX_DEPLOYMENT_TARGET=$MACOSX_DEPLOYMENT_TARGET"
  '-DCMAKE_OSX_ARCHITECTURES=x86_64;arm64'
  -DCMAKE_FIND_USE_PACKAGE_REGISTRY=OFF
  -DCMAKE_FIND_USE_SYSTEM_PACKAGE_REGISTRY=OFF
  -DCMAKE_FIND_USE_CMAKE_ENVIRONMENT_PATH=OFF
  -DCMAKE_FIND_USE_SYSTEM_ENVIRONMENT_PATH=OFF
  '-DCMAKE_IGNORE_PREFIX_PATH=/opt/homebrew;/usr/local'
  "-DCMAKE_PROGRAM_PATH=$QT_STORE_WORK/tools/bin;/usr/bin;/bin;$DEVELOPER_DIR/Toolchains/XcodeDefault.xctoolchain/usr/bin"
  "-DCMAKE_PREFIX_PATH=$QT_STORE_PREFIX"
  -DQT_BUILD_TESTS=OFF -DQT_BUILD_EXAMPLES=OFF -DQT_BUILD_BENCHMARKS=OFF
)

{
  sw_vers
  xcodebuild -version
  xcrun --show-sdk-version
  "$CC" --version
  cmake --version
  ninja --version
  "$QT_STORE_PYTHON" --version
  echo "ImageOS=${ImageOS:-unknown} ImageVersion=${ImageVersion:-unknown}"
  df -h "$QT_STORE_WORK"
} > "$QT_STORE_PREFIX/metadata/environment/${QT_STORE_STAGE:-${GITHUB_JOB:-local}}.txt"
