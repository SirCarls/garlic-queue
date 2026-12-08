#!/bin/sh
# garlic-queue without installing anything. From this folder:
#   ./garlic.sh            opens the setup window
#   ./garlic.sh doctor     checks everything
#   ./garlic.sh ask "..."  asks a question (any garlic-queue command works the same way)
# It runs the copy of garlic-queue next to this file with your Python 3.11 or newer.
here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd) || exit 1
python=""
# Plain python3 first; then versioned names, for systems whose new enough Python is only python3.12 and so on.
for candidate in python3 python python3.14 python3.13 python3.12 python3.11; do
    if command -v "$candidate" >/dev/null 2>&1 &&
       "$candidate" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' 2>/dev/null; then
        python=$candidate
        break
    fi
done
if [ -z "$python" ]; then
    echo "garlic-queue needs Python 3.11 or newer, and none was found."
    echo "Install it with your system's package manager, or from https://www.python.org/downloads/"
    exit 1
fi
# PYTHONPATH (not cd) so file names you give stay relative to the folder you are in.
PYTHONPATH="$here${PYTHONPATH:+:$PYTHONPATH}"
export PYTHONPATH
if [ "$#" -eq 0 ]; then
    set -- setup
fi
exec "$python" -m garlic_queue "$@"
