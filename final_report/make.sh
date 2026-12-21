#!/bin/bash
# Rebuild final.pptx and 演講稿.md from ../ppt/template.pptx, build_final.py and slides/.
# Usage: final_report/make.sh   (needs uv; installs python-pptx into a temporary environment)
set -e
cd "$(dirname "$0")"
uv run --no-project -q --with python-pptx --with lxml python -B -s -E build_final.py
