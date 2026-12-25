#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
python3 -m pip install -q -r requirements.txt
echo "Starting BackdoorFree at http://127.0.0.1:8787 ..."
exec python3 -m uvicorn backend.server:app --host 127.0.0.1 --port 8787 --reload
