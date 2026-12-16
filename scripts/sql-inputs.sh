#!/usr/bin/env bash
# The Qt SQL drivers link external clients. Keep these outside the SDK and logs.
set -euo pipefail
# shellcheck source=scripts/environment.sh
source "$(dirname "$0")/environment.sh"
cd "$QT_STORE_ROOT"
clients="$QT_STORE_WORK/clients"
runtime="$QT_STORE_WORK/verification"
mkdir -p "$clients"/{mimer,postgresql/lib} "$runtime"

if [[ "${1:?Expected base or verify}" == base ]]; then
  "$QT_STORE_PYTHON" scripts/sdk.py fetch iodbc
  (
    cd "$QT_STORE_WORK/sources/iodbc"
    original_path="$PATH"
    PATH="$PATH:${IODBC_BOOTSTRAP_BIN:?Missing iODBC bootstrap tools}"
    for tool in autoconf autoheader automake aclocal glibtoolize; do
      command -v "$tool" || { echo "Missing iODBC bootstrap tool: $tool" >&2; exit 1; }
    done
    ./autogen.sh
    PATH="$original_path"
    MACOSX_DEPLOYMENT_TARGET="$(dependency_target iodbc)"
    CFLAGS="-O -arch arm64 -arch x86_64 -mmacosx-version-min=$MACOSX_DEPLOYMENT_TARGET" \
      ./configure --prefix="$clients/iodbc" --disable-dependency-tracking --disable-gui
    make -j"$QT_STORE_JOBS"
    make install
  )
  test -f "$clients/iodbc/include/sql.h"
  cp -L "$clients/iodbc/lib/libiodbc.2.dylib" "$runtime/"
  # Match the LC_ID_DYLIB recorded in Qt's universal ODBC plugin.
  install_name_tool -id /opt/homebrew/opt/libiodbc/lib/libiodbc.2.dylib "$runtime/libiodbc.2.dylib"
  codesign --force --sign - "$runtime/libiodbc.2.dylib"
  cp -L "$QT_STORE_WORK"/sdk/inputs/openssl/lib/lib{ssl,crypto}.3.dylib "$runtime/"
  cp -R "$QT_STORE_PREFIX"/licenses/{iodbc,openssl} "$runtime/"
elif [[ "$1" != verify ]]; then
  exit 2
fi

# Fetch fresh copies in each job. Never transfer libpq or Mimer between runners.
mimer="$("$QT_STORE_PYTHON" scripts/sdk.py download mimer)"
tar -xzf "$mimer" -C "$clients/mimer" include/mimerapi.h include/mimerrors.h lib/libmimerapi.dylib
strings "$clients/mimer/lib/libmimerapi.dylib" | grep -Fx '11.0.8E' >/dev/null
dmg="$("$QT_STORE_PYTHON" scripts/sdk.py download postgresql)"
(
  mount="$clients/postgres-volume"
  hdiutil attach -readonly -nobrowse -noautoopen -mountpoint "$mount" "$dmg"
  trap 'hdiutil detach "$mount"' EXIT
  pg="$mount/Postgres.app/Contents/Versions/14"
  grep -Eq '^#define PG_VERSION_NUM[[:space:]]+140000$' "$pg/include/pg_config.h"
  cp -R "$pg/include" "$clients/postgresql/"
  cp -L "$pg"/lib/{libpq.5,libssl.1.1,libcrypto.1.1}.dylib "$clients/postgresql/lib/"
)
for library in "$clients"/{mimer,postgresql}/lib/*.dylib "$runtime"/lib{iodbc.2,ssl.3,crypto.3}.dylib; do
  lipo "$library" -verify_arch x86_64 arm64
done
