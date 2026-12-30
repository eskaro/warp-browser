#!/bin/sh
export PYTHONPATH=/app/share/warp-browser:$PYTHONPATH
exec python3 -m warp.main "$@"
