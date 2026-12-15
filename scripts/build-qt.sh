#!/usr/bin/env bash
set -euo pipefail
# shellcheck source=scripts/environment.sh
source "$(dirname "$0")/environment.sh"
stage="${1:?Usage: build-qt.sh base|quick|tools-media}"
modules="$("$QT_STORE_PYTHON" -c 'import json,sys; print(" ".join(json.load(open(sys.argv[1]))["stages"][sys.argv[2]]))' \
  "$QT_STORE_ROOT/config/build.json" "$stage")"
cd "$QT_STORE_ROOT"
for module in $modules; do
  "$QT_STORE_PYTHON" scripts/sdk.py fetch "$module"
  source_dir="$QT_STORE_WORK/sources/$module"
  build_dir="$QT_STORE_WORK/build/$module"
  mkdir -p "$build_dir"
  (
    cd "$build_dir"
    if [[ "$module" == qtbase ]]; then
      "$source_dir/configure" -prefix "$QT_STORE_PREFIX" -opensource -confirm-license \
        -release -shared -framework -feature-appstore-compliant -feature-relocatable \
        -openssl-linked -qt-zlib -qt-libpng -qt-libjpeg -qt-pcre -qt-sqlite \
        -nomake tests -nomake examples -- "${qt_store_cmake_args[@]}" \
        -DFEATURE_testlib=ON -DFEATURE_securetransport=ON -DFEATURE_sql_sqlite=ON \
        -DFEATURE_sql_odbc=OFF -DFEATURE_sql_psql=OFF -DFEATURE_sql_mysql=OFF \
        -DFEATURE_sql_mimer=OFF -DFEATURE_sql_oci=OFF -DFEATURE_sql_ibase=OFF \
        "-DOPENSSL_ROOT_DIR=$QT_STORE_PREFIX/external" -DOPENSSL_USE_STATIC_LIBS=OFF
    else
      # A nonempty array also works with nounset in macOS's Bash 3.2.
      module_options=("-DCMAKE_INSTALL_PREFIX=$QT_STORE_PREFIX")
      if [[ "$module" == qttools ]]; then
        module_options+=(-DFEATURE_qdoc=OFF -DFEATURE_clang=OFF -DFEATURE_assistant=OFF \
          -DFEATURE_designer=OFF -DFEATURE_distancefieldgenerator=OFF)
      elif [[ "$module" == qtmultimedia ]]; then
        module_options+=("-DFFMPEG_DIR=$QT_STORE_PREFIX/external" -DQT_DEPLOY_FFMPEG=ON -DFEATURE_ffmpeg=ON)
      fi
      "$QT_STORE_PREFIX/bin/qt-configure-module" "$source_dir" -- \
        "${qt_store_cmake_args[@]}" "${module_options[@]}"
    fi
    cmake --build . --parallel "$QT_STORE_JOBS"
    cmake --install .
    mkdir -p "$QT_STORE_PREFIX/metadata/configure/$module"
    for report in CMakeCache.txt config.summary config.opt; do
      if [[ -f "$report" ]]; then
        cp "$report" "$QT_STORE_PREFIX/metadata/configure/$module/"
      fi
    done
  ) 2>&1 | tee "$QT_STORE_WORK/logs/$module.log"
  rm -rf "$build_dir" "$source_dir"
  df -h "$QT_STORE_WORK"
done
"$QT_STORE_PYTHON" scripts/sdk.py normalize "$QT_STORE_PREFIX"
"$QT_STORE_PYTHON" scripts/sdk.py audit-binaries "$QT_STORE_PREFIX"
