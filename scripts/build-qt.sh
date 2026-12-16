#!/usr/bin/env bash
set -euo pipefail
# shellcheck source=scripts/environment.sh
source "$(dirname "$0")/environment.sh"
stage="${1:?Usage: build-qt.sh base|quick|quick3d|tools-media}"
modules="$("$QT_STORE_PYTHON" -c 'import json,sys; print(" ".join(json.load(open(sys.argv[1]))["stages"][sys.argv[2]]))' \
  "$QT_STORE_ROOT/config/build.json" "$stage")"
cd "$QT_STORE_ROOT"
inputs="$QT_STORE_WORK/sdk/inputs"
clients="$QT_STORE_WORK/clients"
if [[ "$stage" == base ]]; then
  bash scripts/sql-inputs.sh base
fi
for module in $modules; do
  if [[ "$module" == qttools ]]; then
    archive="$("$QT_STORE_PYTHON" scripts/sdk.py download libclang)"
    tar -xf "$archive" -C "$QT_STORE_WORK"
    rm "$archive"
    test -f "$QT_STORE_WORK/libclang/lib/cmake/llvm/LLVMConfig.cmake"
    mkdir -p "$QT_STORE_PREFIX/licenses/libclang"
    cp "$("$QT_STORE_PYTHON" scripts/sdk.py download llvm-license)" "$QT_STORE_PREFIX/licenses/libclang/"
  fi
  "$QT_STORE_PYTHON" scripts/sdk.py fetch "$module"
  source_dir="$QT_STORE_WORK/sources/$module"
  build_dir="$QT_STORE_WORK/build/$module"
  mkdir -p "$build_dir"
  (
    qt_store_cmake_args+=(-DQT_INSTALL_CONFIG_INFO_FILES=ON -DQT_GENERATE_SBOM=ON)
    cd "$build_dir"
    if [[ "$module" == qtbase ]]; then
      "$source_dir/configure" -prefix "$QT_STORE_PREFIX" -opensource -confirm-license \
        -release -force-debug-info -separate-debug-info -headersclean \
        -shared -framework -feature-appstore-compliant -feature-relocatable \
        -openssl-runtime -system-zlib -qt-libpng -qt-libjpeg -qt-pcre -qt-sqlite \
        -nomake tests -nomake examples -- "${qt_store_cmake_args[@]}" \
        -DFEATURE_testlib=ON -DFEATURE_securetransport=ON -DFEATURE_sql_sqlite=ON \
        -DFEATURE_sql_odbc=ON -DFEATURE_sql_psql=ON -DFEATURE_sql_mysql=OFF \
        -DFEATURE_sql_mimer=ON -DFEATURE_sql_oci=OFF -DFEATURE_sql_ibase=OFF \
        "-DOPENSSL_ROOT_DIR=$inputs/openssl" -DOPENSSL_USE_STATIC_LIBS=OFF \
        "-DODBC_INCLUDE_DIR=$clients/iodbc/include" \
        "-DODBC_LIBRARY=$QT_STORE_WORK/verification/libiodbc.2.dylib" \
        "-DPostgreSQL_INCLUDE_DIR=$clients/postgresql/include" \
        "-DPostgreSQL_LIBRARY=$clients/postgresql/lib/libpq.5.dylib" \
        "-DMimerSQL_ROOT=$clients/mimer"
    else
      module_options=(-DINPUT_headersclean=ON -DCMAKE_BUILD_TYPE=RelWithDebInfo -DFEATURE_gds=OFF)
      # qmlls and the Help plugin need these private archives only during the build.
      if [[ "$module" == qtlanguageserver ]]; then
        module_options+=("-DCMAKE_INSTALL_PREFIX=$inputs/qtlanguageserver")
      else
        module_options+=("-DCMAKE_INSTALL_PREFIX=$QT_STORE_PREFIX"
                         "-DQT_ADDITIONAL_PACKAGES_PREFIX_PATH=$inputs/qtlanguageserver")
      fi
      if [[ "$module" == qttools ]]; then
        module_options+=("-DLLVM_INSTALL_DIR=$QT_STORE_WORK/libclang" -DFEATURE_qdoc=ON
                         -DFEATURE_clang=ON -DFEATURE_assistant=ON -DFEATURE_designer=ON
                         -DFEATURE_distancefieldgenerator=ON)
      elif [[ "$module" == qtmultimedia ]]; then
        module_options+=("-DFFMPEG_DIR=$inputs/ffmpeg" -DQT_DEPLOY_FFMPEG=ON
                         -DFEATURE_ffmpeg=ON -DFEATURE_spatialaudio_quick3d=ON)
      fi
      "$QT_STORE_PREFIX/bin/qt-configure-module" "$source_dir" -- \
        "${qt_store_cmake_args[@]}" "${module_options[@]}"
    fi
    "$QT_STORE_PYTHON" "$QT_STORE_ROOT/scripts/sdk.py" check-summary "$module" config.summary
    cmake --build . --parallel "$QT_STORE_JOBS"
    cmake --install .
    # Separate debug bundles are not part of the installer SDK.
    find "$QT_STORE_PREFIX" -type d -name '*.dSYM' -prune -exec rm -rf {} +
    mkdir -p "$QT_STORE_PREFIX/metadata/configure/$module"
    for report in CMakeCache.txt config.summary config.opt; do
      if [[ -f "$report" ]]; then
        cp "$report" "$QT_STORE_PREFIX/metadata/configure/$module/"
      fi
    done
  ) 2>&1 | tee "$QT_STORE_WORK/logs/$module.log"
  rm -rf "$build_dir" "$source_dir"
  if [[ "$module" == qtbase ]]; then
    rm -rf "$inputs/openssl" "$clients"
    for folder in bin libexec; do
      printf '%s\n' '[Paths]' 'Documentation=../../Docs/Qt-6.10.1' 'Examples=../../Examples/Qt-6.10.1' 'Prefix=..' \
        > "$QT_STORE_PREFIX/$folder/qt.conf"
    done
  elif [[ "$module" == qttools ]]; then
    rm -rf "$QT_STORE_WORK/libclang"
  fi
  df -h "$QT_STORE_WORK"
done
"$QT_STORE_PYTHON" scripts/sdk.py normalize "$QT_STORE_PREFIX"
"$QT_STORE_PYTHON" scripts/sdk.py audit-binaries "$QT_STORE_PREFIX"
