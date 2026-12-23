#!/bin/sh
# Double-click in Finder or pass an SMB address from Terminal.
set -eu
cd -P "$(dirname "$0")"
if ! command -v python3 >/dev/null || ! python3 -c 'import sys; sys.exit(sys.version_info < (3, 9))'; then
    echo '请先在这台 Mac 上安装 Python 3.9 或更新版本，再打开 Mount.command。' >&2
    exit 2
fi
exec python3 -B -m inkrelay.mount "$@"
