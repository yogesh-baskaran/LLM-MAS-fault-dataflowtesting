#!/usr/bin/env bash
# Compatibility entry point for rebuilding the additional agent services.
exec bash "$(dirname -- "$0")/setup.sh" --multi-only
