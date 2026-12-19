#!/usr/bin/env bash
# Arch Linux setup: sudo pacman -S --needed python git
set -euo pipefail
cd "$(dirname "$0")/../.."
python -c "import sys; sys.exit(sys.version_info < (3, 14))" || { echo "Python 3.14+ needed: sudo pacman -Syu python  (or: uv python install 3.15)"; exit 1; }
python -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m playwright install chromium   # TikTok uploads
[ -f config.yaml ] || cp "config.example.${1:-nas}.yaml" config.yaml   # ./setup.sh pc|nas
mkdir -p secrets
echo "Next: edit config.yaml, put client_secret.json into secrets/, then:"
echo "  .venv/bin/python -m nightshift check"
echo "  .venv/bin/python -m nightshift auth my-vods   (add --no-browser on a headless NAS)"
