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
  for arch in x86_64 arm64; do
    build_dir="$QT_STORE_WORK/build/$dependency-$arch"
    prefix="$QT_STORE_WORK/dependencies/$dependency/$arch"
    mkdir -p "$build_dir"
    (
      cd "$build_dir"
      if [[ "$dependency" == openssl ]]; then
        target="darwin64-$arch-cc"
        "$source_dir/Configure" "$target" shared no-tests no-module \
          --prefix="$prefix" --libdir=lib --openssldir=/etc/ssl \
          "-arch $arch" "-isysroot $SDKROOT" "-mmacosx-version-min=$MACOSX_DEPLOYMENT_TARGET" \
          -Wl,-headerpad_max_install_names
        make -j"$QT_STORE_JOBS"
        make install_sw
      else
        "$source_dir/configure" --prefix="$prefix" --arch="$arch" --target-os=darwin \
          --cc="$CC" --cxx="$CXX" --sysroot="$SDKROOT" --enable-cross-compile \
          --enable-shared --disable-static --enable-pic --disable-programs --disable-doc \
          --disable-debug --disable-autodetect --disable-avdevice \
          --pkg-config=/usr/bin/false \
          --enable-pthreads --enable-zlib --enable-iconv --extra-libs=-liconv \
          "--x86asmexe=$QT_STORE_WORK/tools/bin/nasm" \
          --disable-avfilter --disable-postproc --enable-openssl \
          --enable-videotoolbox --enable-audiotoolbox \
          --extra-cflags="-arch $arch -mmacosx-version-min=$MACOSX_DEPLOYMENT_TARGET -I$QT_STORE_PREFIX/external/include" \
          --extra-ldflags="-arch $arch -mmacosx-version-min=$MACOSX_DEPLOYMENT_TARGET -L$QT_STORE_PREFIX/external/lib -Wl,-headerpad_max_install_names"
        "$QT_STORE_PYTHON" "$QT_STORE_ROOT/scripts/sdk.py" check-ffmpeg "$build_dir"
        mkdir -p "$QT_STORE_PREFIX/metadata/configure/ffmpeg-$arch"
        cp config.h config_components.h ffbuild/config.mak \
          "$QT_STORE_PREFIX/metadata/configure/ffmpeg-$arch/"
        make -j"$QT_STORE_JOBS"
        make install
      fi
    ) 2>&1 | tee "$QT_STORE_WORK/logs/$dependency-$arch.log"
    # Only the installed development package is needed by later stages.
    rm -rf "$build_dir"
    df -h "$QT_STORE_WORK"
  done
  "$QT_STORE_PYTHON" scripts/sdk.py merge "$dependency"
  rm -rf "$source_dir" "$QT_STORE_WORK/dependencies/$dependency"
done

# Qt plugins and developer tools use the SDK's common runtime library directory.
mkdir -p "$QT_STORE_PREFIX/lib"
for library in "$QT_STORE_PREFIX"/external/lib/*.dylib; do
  ln -s "../external/lib/$(basename "$library")" "$QT_STORE_PREFIX/lib/$(basename "$library")"
done
"$QT_STORE_PYTHON" scripts/sdk.py normalize "$QT_STORE_PREFIX"
"$QT_STORE_PYTHON" scripts/sdk.py audit-binaries "$QT_STORE_PREFIX"
