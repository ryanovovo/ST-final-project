#!/bin/bash
# Rebuild progress.pptx and 演講稿.md from template.pptx and build_deck.py.
# Usage: ppt/make.sh   (needs uv; installs python-pptx into a temporary environment)
# Set PPTX_VALIDATE to the pptx skill's scripts/office/validate.py to also validate the output.
set -e
cd "$(dirname "$0")"
py() { uv run --no-project -q --with python-pptx --with defusedxml --with lxml python -s -E "$@"; }
py build_deck.py
if [ -n "$PPTX_VALIDATE" ]; then
    py "$PPTX_VALIDATE" progress.pptx --original template.pptx
fi
