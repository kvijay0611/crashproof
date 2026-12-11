#!/usr/bin/env bash
# Build step for free Render: Python 3.12 wheels + frontend assets.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

python -m pip install --upgrade pip
python -m pip install -r backend/requirements.txt

export NVM_DIR="${HOME}/.nvm"
if [[ ! -s "${NVM_DIR}/nvm.sh" ]]; then
  curl -fsSL https://raw.githubusercontent.com/nvm-sh/nvm/v0.40.1/install.sh | bash
fi
# shellcheck disable=SC1091
. "${NVM_DIR}/nvm.sh"
nvm install 22
nvm use 22

cd frontend
# Render sets NODE_ENV=production, which would skip @types/* and vite.
npm ci --include=dev
npm run build
