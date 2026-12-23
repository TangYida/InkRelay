#!/bin/sh
# macOS Finder can open this file directly. It also works from a POSIX shell.
set -eu
cd -P "$(dirname "$0")"
if ! command -v python3 >/dev/null || ! python3 -c 'import sys; sys.exit(sys.version_info < (3, 9))'; then
    echo '请先安装 Python 3.9 或更新版本，然后再打开 Start.command。' >&2
    exit 2
fi
exec python3 -B -m inkrelay start "$@"
