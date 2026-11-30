#!/bin/bash
set -euo pipefail

bundle=$(cd -- "$(dirname -- "$0")" && pwd)
usage() {
    echo "Usage: bash start-preview.sh [--help]"
    echo "Pairs this MacBook with CC Fleet, then opens Antigravity for a scripted file-edit preview."
}
if [[ $# -gt 0 ]]; then
    if [[ $# -eq 1 && $1 == --help ]]; then usage; exit 0; fi
    usage >&2
    exit 2
fi

if [[ ! -d /Applications/Antigravity.app ]]; then
    echo "Install Google's Antigravity desktop app in Applications from https://antigravity.google/download, then run this command again." >&2
    exit 1
fi
if ! command -v python3 >/dev/null || ! python3 -I -c 'import sys; sys.exit(sys.version_info < (3, 9))'; then
    echo "This preview requires Python 3.9 or newer. Install Python for macOS from https://www.python.org/downloads/macos/." >&2
    exit 1
fi
cd -- "$bundle"
python3 -I laptop/ccfleet pair gemini
exec python3 -I tools/antigravity_desktop_preview.py
