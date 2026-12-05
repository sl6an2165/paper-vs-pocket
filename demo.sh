#!/bin/sh
# One command, no key, no network: rebuild the page from recorded real data.
cd "$(dirname "$0")" && python3 pvp.py --demo --out report && echo "Open report/index.html in your browser."
