#!/bin/sh
set -eu
cd "$(dirname "$0")"
if [ ! -x .venv/bin/python ]; then
    python3 -m venv .venv
fi
if ! cmp -s requirements.txt .venv/countarc-installed.txt; then
    .venv/bin/python -m pip install -r requirements.txt
    cp requirements.txt .venv/countarc-installed.txt
fi
exec .venv/bin/python desktop.py
