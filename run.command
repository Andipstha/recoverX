#!/bin/bash
cd "$(dirname "$0")"
if [ -x .venv/bin/python ]; then
  exec .venv/bin/python -m recoverx
else
  exec python3 -m recoverx
fi
