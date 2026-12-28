#!/bin/sh
# Keep both standalone downloads identical so either works without a checkout.
set -eu
umask 077

fail() { printf '%s\n' "$*" >&2; exit 1; }
[ "$#" -eq 0 ] || fail "Usage: ${0##*/} (interactive setup, no arguments)"
[ -t 0 ] && [ -t 1 ] || fail 'Run this script in an interactive terminal.'
case "$(uname -s)" in
    Linux|Darwin) ;;
    *) fail 'SMoA supports Linux and macOS only.' ;;
esac

printf '%s\n' 'Setup downloads SMoA and Python (via uv) only if needed.'
printf '%s' 'Install Filegnos if missing, start its local service if needed and use its existing index to find AI applications and models for the SMoA setup prompt? [y/N] > '
IFS= read -r answer || exit 0
case "$answer" in
    [yY]|[yY][eE][sS]|[sS]|[sS][iI]|sì|Sì|SÌ) ;;
    *) printf '%s\n' 'Setup stopped.'; exit 0 ;;
esac

starting_dir=$(pwd -P)
script_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P)
launcher_path="$script_dir/${0##*/}"
export PATH="$PATH:${ASDF_DATA_DIR:-$HOME/.asdf}/shims:$HOME/.local/bin:/opt/homebrew/bin"
source_dir="$script_dir"
if [ ! -f "$source_dir/smoa.py" ]; then
    source_dir="$HOME/.cache/smoa/launcher-source-v12"
    if [ ! -d "$source_dir" ]; then
        command -v git >/dev/null && git --version >/dev/null || fail 'Git is required to download SMoA.'
        mkdir -p "${source_dir%/*}"
        git clone --depth 1 https://github.com/chirale/smoa.git "$source_dir"
    fi
fi
[ -f "$source_dir/smoa.py" ] && [ -f "$source_dir/filegnos_setup.py" ] || fail "Incomplete SMoA checkout at $source_dir"
printf 'Using SMoA from %s\n' "$source_dir"

# Keep the selected interpreter, including an activated virtual environment.
python_bin=''
for candidate in python3 python; do
    if python_bin=$("$candidate" -B -P "$source_dir/filegnos_setup.py" --launcher-python 2>/dev/null); then
        break
    fi
    python_bin=''
done
if [ -z "$python_bin" ]; then
    if ! command -v uv >/dev/null; then
        installer=$(mktemp "${TMPDIR:-/tmp}/smoa-uv.XXXXXXXX")
        trap 'rm -f "$installer"' EXIT
        curl -fsSL --proto '=https' --proto-redir '=https' https://astral.sh/uv/install.sh -o "$installer"
        UV_NO_MODIFY_PATH=1 sh "$installer"
        rm -f "$installer"
        trap - EXIT
    fi
    uv python install 3.14
    python_bin=$(uv python find --managed-python 3.14)
fi
exec "$python_bin" -B "$source_dir/smoa.py" prepare-setup --repo "$starting_dir" --launcher "$launcher_path"
