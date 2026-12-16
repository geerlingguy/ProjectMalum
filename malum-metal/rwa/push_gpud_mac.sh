#!/usr/bin/env bash
# Project Malum: build malum_gpud on a Mac and install it on the Pi's running macOS without rebooting.
# Unlike the WindowServer plug-in, the daemon is not held to the TrustCache (an ad-hoc signed build runs), so
# reinstalling it and restarting its LaunchDaemon is enough. One-time setup: ../README.md, "Daemon test loop on a Mac".
#
#   MALUM_HOST=root@<pi macOS address>  AIR_SRC=<AIR sources>  WORK=<mesa-macos work dir>  ./push_gpud_mac.sh
set -euo pipefail
((BASH_VERSINFO[0] >= 4)) || { echo "needs bash 4+: run with \"\$(brew --prefix)/bin/bash $0\"" >&2; exit 1; }
HERE=$(cd "$(dirname "$0")" && pwd)
: "${MALUM_HOST:?set MALUM_HOST, e.g. root@10.0.2.42}" "${AIR_SRC:?set AIR_SRC}" "${WORK:?set WORK}"
export AIR_SRC WORK MACOS_SDK="${MACOS_SDK:-$(xcrun --show-sdk-path)}"
export PATH="$(brew --prefix llvm)/bin:$(brew --prefix lld)/bin:$PATH"
"$BASH" "$HERE/build_rwa_macos.sh"
scp -q "$WORK/out/rwa/malum_gpud" "$MALUM_HOST:/tmp/malum_gpud.new"
# Keeps the first daemon replaced each day as malum_gpud-backup-YYYYMMDD
ssh "$MALUM_HOST" 'set -e; d=/usr/local/libexec/malum_gpud; b=$d-backup-$(date +%Y%m%d); [ -e "$b" ] || cp "$d" "$b"
install -m 755 /tmp/malum_gpud.new "$d"; launchctl kickstart -k system/local.malum.gpud; sleep 3; tail -4 /var/log/malum_gpud.log'
