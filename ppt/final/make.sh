#!/bin/bash
# Rebuild final.pptx and 演講稿.md from ../template.pptx and build_final.py.
# Usage: ppt/final/make.sh   (needs uv; installs python-pptx into a temporary environment)
set -e
cd "$(dirname "$0")"
uv run --no-project -q --with python-pptx --with lxml python -B -s -E build_final.py
