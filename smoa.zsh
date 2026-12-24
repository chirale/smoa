#!/bin/zsh
# Standalone macOS launcher. Copy this file to ~/smoa.zsh and run: zsh ~/smoa.zsh
set -eu
set -o pipefail
umask 077

fail() { printf '%s\n' "$*" >&2; exit 1; }

[[ $# -le 1 ]] || fail 'Usage: zsh ~/smoa.zsh [config.json]'
[[ $(uname -s) == Darwin && $(uname -m) == arm64 ]] ||
    fail 'SMoA requires macOS on Apple Silicon. Use a native arm64 terminal.'
[[ -t 0 && -t 1 ]] || fail 'Run this script in an interactive terminal.'

# Preserve the caller's working directory: it may be the target Git project.
# Include asdf without sourcing or changing the user's shell configuration.
export PATH="${ASDF_DATA_DIR:-$HOME/.asdf}/shims:$HOME/.local/bin:/opt/homebrew/bin:$PATH"
command -v git >/dev/null && git --version >/dev/null ||
    fail 'Git is required. Install the macOS command line tools: xcode-select --install'

launcher="$HOME/.local/bin/smoa"
config="${1:-$HOME/.config/smoa/mac.json}"
if [[ $# -eq 1 && ! -f "$config" ]]; then
    fail "Configuration not found: $config"
fi

if [[ ! -x "$launcher" || ! -f "$config" ]]; then
    # SMoA itself only needs the Python standard library (3.11+).
    if command -v python3 >/dev/null && python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null; then
        python_bin=$(python3 -c 'import sys; print(sys.executable)')
    else
        if ! command -v uv >/dev/null; then
            printf '%s\n' 'Installing uv for Python management...'
            curl -LsSf https://astral.sh/uv/install.sh | UV_NO_MODIFY_PATH=1 sh
        fi
        uv python install 3.14
        python_bin=$(uv python find 3.14)
    fi

    source_dir="$HOME/.cache/smoa/launcher-source"
    if [[ ! -d "$source_dir" ]]; then
        mkdir -p "${source_dir%/*}"
        git clone --depth 1 https://github.com/chirale/smoa.git "$source_dir"
    fi
    [[ -f "$source_dir/smoa.py" ]] || fail "Incomplete checkout: $source_dir"
    "$python_bin" "$source_dir/smoa.py" install
    # Choosing cancel in the installer is successful, but must not start a run.
    [[ -x "$launcher" && -f "$config" ]] || exit 0
fi

printf '%s\n' \
    'Stop Unsloth Studio and other inference servers before continuing.' \
    'SMoA will start the configured engines itself.' \
    "Configuration: $config" \
    'Missing models, engines, OpenCode routes or project checks must be configured first.'

# A distinct benchmark puts calibration and role selection BEFORE the task prompt.
# Do not confuse probe (service checks) with benchmark (calibration).
results_root="$HOME/.local/share/smoa/launcher-runs"
mkdir -p "$results_root"
session_dir=$(mktemp -d "$results_root/session.XXXXXX")
printf 'Results: %s\n' "$session_dir"
"$launcher" benchmark "$config" --out "$session_dir/calibration"
selected="$session_dir/calibration/selected-config.json"
[[ -f "$selected" ]] || fail \
    'No confirmed calibration/role mapping. Run again, answer yes to calibration and confirm the mapping.'

printf '\nInitial prompt > '
IFS= read -r prompt
[[ -n "${prompt//[[:space:]]/}" ]] || fail 'The prompt cannot be empty.'
exec "$launcher" run "$selected" --prompt "$prompt" --out "$session_dir/task"
