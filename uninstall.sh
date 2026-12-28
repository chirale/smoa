#!/bin/sh
# Use the trusted checkout. The installed CLI may be broken or absent.
set -eu
umask 077
source_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P)
tool="$source_dir/uninstall.py"
[ -f "$tool" ] && [ -f "$source_dir/install_state.py" ] || { echo 'Run uninstall.sh from a complete SMoA checkout.' >&2; exit 1; }

for python_bin in python3 python; do
    if "$python_bin" -I -B -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null; then
        exec "$python_bin" -I -B "$tool" "$@"
    fi
done
# A standalone launcher may have provisioned Python only through uv.
PATH="$PATH:$HOME/.local/bin:/opt/homebrew/bin"
if command -v uv >/dev/null && python_bin=$(uv python find --offline --no-config --no-project --managed-python --no-python-downloads '>=3.11' 2>/dev/null); then
    exec "$python_bin" -I -B "$tool" "$@"
fi
echo 'SMoA uninstall requires Python 3.11 or later.' >&2
exit 1
