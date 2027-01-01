#!/usr/bin/env bash
# Builds tizen/build/ChairFrame.wgt and, with TV=<address>, installs it and opens it (README.md). Needs Tizen Studio
# with the TV extension, and a Samsung certificate profile that has this TV in it.
#   SERVER  the ChairFrame server              (http://192.168.1.13:8090)
#   DEVICE  the TV's device id on the server   (samsung-tv)
#   NAME    its name in the web UI             (Samsung TV)
#   PROFILE the certificate profile            (tv)
set -euo pipefail
cd "$(dirname "$0")"

TIZEN="${TIZEN_STUDIO:-$HOME/tizen-studio}"
SERVER="${SERVER:-http://192.168.1.13:8090}" DEVICE="${DEVICE:-samsung-tv}" NAME="${NAME:-Samsung TV}"
PROFILE="${PROFILE:-tv}"
[[ "$DEVICE" =~ ^[a-z0-9][a-z0-9-]{0,39}$ ]] || { echo "DEVICE: lower-case letters, digits and -" >&2; exit 1; }

rm -rf build && mkdir -p build && cp -r app build/src
python3 - "$SERVER" "$DEVICE" "$NAME" > build/src/settings.js <<'PY'
import json, sys
server, device, name = sys.argv[1:]
print("// Which server, and who this TV is to it: written by build.sh")
print("var CHAIRFRAME = " + json.dumps({"server": server.rstrip("/"), "device": device, "name": name}) + ";")
PY
"$TIZEN/tools/ide/bin/tizen" build-web -- "$PWD/build/src" >/dev/null
"$TIZEN/tools/ide/bin/tizen" package -t wgt -s "$PROFILE" -- "$PWD/build/src/.buildResult" >/dev/null
mv build/src/.buildResult/ChairFrame.wgt build/
echo "Built tizen/build/ChairFrame.wgt for $DEVICE on $SERVER"

if [ -n "${TV:-}" ]; then
  sdb="$TIZEN/tools/sdb"
  timeout 15 "$sdb" connect "$TV" >/dev/null
  timeout 120 "$TIZEN/tools/ide/bin/tizen" install -n build/ChairFrame.wgt -s "$TV:26101" | grep -q "successfully installed"
  timeout 30 "$TIZEN/tools/ide/bin/tizen" run -p ChairFrmTV.ChairFrame -s "$TV:26101" >/dev/null
  echo "Installed and opened on $TV"
fi
