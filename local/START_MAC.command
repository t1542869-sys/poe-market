#!/bin/bash
cd "$(dirname "$0")"
exec python3 -E -s app.py --open
