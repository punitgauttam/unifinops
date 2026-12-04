#!/usr/bin/env bash
set -euo pipefail

# Resolve a reproducible lockfile once, then install exactly the locked dependencies.
uv lock
uv sync --all-groups
