#!/usr/bin/env bash
# One-shot local setup for Kali Linux / Debian / Ubuntu. Safe to re-run.
set -euo pipefail
cd "$(dirname "$0")/.."

if ! command -v python3 >/dev/null; then
  echo "Installing Python…"; sudo apt-get update && sudo apt-get install -y python3 python3-venv python3-pip
fi
python3 - <<'PY'
import sys
if sys.version_info < (3, 11):
    sys.exit(f"Python 3.11+ required, found {sys.version.split()[0]}")
PY
python3 -m venv --help >/dev/null 2>&1 || { sudo apt-get update && sudo apt-get install -y python3-venv; }

[ -d .venv ] || python3 -m venv .venv
# shellcheck disable=SC1091
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements-dev.txt

if [ ! -f .env ]; then
  cp .env.example .env
  python -m app.cli generate-key > /tmp/applyflow-keys.$$
  while IFS='=' read -r k v; do sed -i "s|^$k=.*|$k=$v|" .env; done < /tmp/applyflow-keys.$$
  rm -f /tmp/applyflow-keys.$$
  chmod 600 .env
  echo "Created .env with fresh random keys (edit Google OAuth values later)."
fi

python -m app.cli init-db
echo
echo "Setup complete. Next:"
echo "  source .venv/bin/activate"
echo "  python -m app.cli create-user          # create your login"
echo "  uvicorn app.main:app --reload          # open http://127.0.0.1:8000"
