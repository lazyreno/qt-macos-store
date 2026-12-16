#!/usr/bin/env bash
set -euo pipefail
# shellcheck source=scripts/environment.sh
source "$(dirname "$0")/environment.sh"
cd "$QT_STORE_ROOT"

# Build a pinned host assembler without exposing Homebrew to dependency lookup.
"$QT_STORE_PYTHON" scripts/sdk.py fetch nasm
mkdir -p "$QT_STORE_WORK/build/nasm"
(
  cd "$QT_STORE_WORK/build/nasm"
  "$QT_STORE_WORK/sources/nasm/configure" --prefix="$QT_STORE_WORK/tools"
  make dirs
  make -j"$QT_STORE_JOBS" nasm
  cp nasm "$QT_STORE_WORK/tools/bin/nasm"
) 2>&1 | tee "$QT_STORE_WORK/logs/nasm.log"
rm -rf "$QT_STORE_WORK/build/nasm" "$QT_STORE_WORK/sources/nasm"

for dependency in openssl ffmpeg; do
  "$QT_STORE_PYTHON" scripts/sdk.py fetch "$dependency"
  source_dir="$QT_STORE_WORK/sources/$dependency"
  deployment_target="$(dependency_target "$dependency")"
  for arch in x86_64 arm64; do
    build_dir="$QT_STORE_WORK/build/$dependency-$arch"
    prefix="$QT_STORE_WORK/dependencies/$dependency/$arch"
    mkdir -p "$build_dir"
    (
      cd "$build_dir"
      export MACOSX_DEPLOYMENT_TARGET="$deployment_target"
      if [[ "$dependency" == openssl ]]; then
        target="darwin64-$arch-cc"
        "$source_dir/Configure" "$target" shared no-tests no-ssl3-method enable-ec_nistp_64_gcc_128 \
          --prefix="$prefix" --libdir=lib --openssldir=/etc/ssl \
          "-arch $arch" "-isysroot $SDKROOT" "-mmacosx-version-min=$MACOSX_DEPLOYMENT_TARGET" \
          -Wl,-headerpad_max_install_names
        make -j"$QT_STORE_JOBS"
        make install_sw
      else
        "$source_dir/configure" --prefix="$prefix" --arch="$arch" --target-os=darwin \
          --cc="$CC -arch $arch" --cxx="$CXX -arch $arch" --sysroot="$SDKROOT" --enable-cross-compile \
          --enable-shared --disable-static --enable-pic --disable-programs --disable-doc \
          --disable-debug --enable-network --disable-lzma --disable-vulkan \
          --pkg-config=/usr/bin/false \
          "--x86asmexe=$QT_STORE_WORK/tools/bin/nasm" \
          --disable-v4l2-m2m --disable-decoder=truemotion1 --disable-openssl --enable-securetransport \
          --extra-cflags="-arch $arch -mmacosx-version-min=$MACOSX_DEPLOYMENT_TARGET" \
          --extra-ldflags="-arch $arch -mmacosx-version-min=$MACOSX_DEPLOYMENT_TARGET -Wl,-headerpad_max_install_names"
        "$QT_STORE_PYTHON" "$QT_STORE_ROOT/scripts/sdk.py" check-ffmpeg "$build_dir"
        mkdir -p "$QT_STORE_PREFIX/metadata/configure/ffmpeg-$arch"
        cp config.h config_components.h ffbuild/config.mak \
          "$QT_STORE_PREFIX/metadata/configure/ffmpeg-$arch/"
        make -j"$QT_STORE_JOBS"
        make install
        grep -Fx "#define FFMPEG_VERSION \"$(cat "$source_dir/VERSION")\"" libavutil/ffversion.h
      fi
    ) 2>&1 | tee "$QT_STORE_WORK/logs/$dependency-$arch.log"
    # Only the installed development package is needed by later stages.
    rm -rf "$build_dir"
    df -h "$QT_STORE_WORK"
  done
  "$QT_STORE_PYTHON" scripts/sdk.py merge "$dependency"
  inputs="$QT_STORE_WORK/sdk/inputs/$dependency"
  "$QT_STORE_PYTHON" scripts/sdk.py normalize "$inputs"
  "$QT_STORE_PYTHON" scripts/sdk.py audit-binaries "$inputs"
  if [[ "$dependency" == ffmpeg ]]; then
    "$QT_STORE_PYTHON" scripts/sdk.py check-media "$inputs/lib"
  fi
  rm -rf "$source_dir" "$QT_STORE_WORK/dependencies/$dependency"
done
