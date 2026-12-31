#!/usr/bin/env bash
# The upstream packager includes extra executables and cannot enforce isolation.
echo "AppImage packaging is disabled. Use ./freefall-isolated from the reviewed checkout." >&2
exit 1
