#!/bin/bash
# Script to remove backup yaml files ending in .yml.bak, _yml.bak, or _yml_*.bak.
# Excludes virtual environment directories (.venv and .venv.314) from the search.
# Follows symlinks during the search (because I need it to), hence the unfortunate complexity
find -L . -not -path '*/.venv' -not -path '*/.venv/*' \
        -not -path '*/.venv.314' -not -path '*/.venv.314/*' \
        \( -name '*.yml.bak' -o -name '*_yml.bak' -o -name '*_yml_*.bak' \) -type f -delete
