#!/bin/zsh
# Interactive macOS setup. Copy to ~/install_prompt.zsh and run: zsh ~/install_prompt.zsh
set -eu
set -o pipefail
umask 077

fail() { printf '%s\n' "$*" >&2; exit 1; }

[[ $# -eq 0 ]] || fail 'Usage: zsh ~/install_prompt.zsh (interactive setup; no arguments)'
[[ $(uname -s) == Darwin && $(uname -m) == arm64 ]] ||
    fail 'SMoA requires macOS on Apple Silicon. Use a native arm64 terminal.'
[[ -t 0 && -t 1 ]] || fail 'Run this script in an interactive terminal.'

# Keep the original working directory for the assistant's discovery.
starting_dir=$(pwd -P)
script_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P)
launcher_path="$script_dir/${0##*/}"
config="$HOME/.config/smoa/mac.json"

ask_setup_prompt() {
    printf 'Produce and copy the setup prompt for your preferred assistant? [y/N] > '
    IFS= read -r answer || exit 0
    case "$answer" in
        [yY]|[yY][eE][sS]|[sS]|[sS][iI]|sì|Sì|SÌ) ;;
        *) printf '%s\n' 'Setup stopped.'; exit 0 ;;
    esac
}

# Every invocation follows the same setup flow. Declining happens before
# downloads, runtime bootstrap or file creation, even with an existing config.
ask_setup_prompt

# Preserve the caller's active Python/venv and version-manager precedence.
export PATH="$PATH:${ASDF_DATA_DIR:-$HOME/.asdf}/shims:$HOME/.local/bin:/opt/homebrew/bin"
launcher="$HOME/.local/bin/smoa"
checkout=false
if [[ -f "$script_dir/smoa.py" ]]; then
    checkout=true
    source_dir="$script_dir"
fi
smoa_command=("$launcher")
installed_current=false
if [[ "$checkout" == false && -x "$launcher" ]]; then
    cli_help=$("$launcher" --help 2>/dev/null) || cli_help=''
    card_help=$("$launcher" launcher-check --help 2>/dev/null) || card_help=''
    credential_help=$("$launcher" credentials --help 2>/dev/null) || credential_help=''
    setup_help=$("$launcher" setup-prompt --help 2>/dev/null) || setup_help=''
    validation_help=$("$launcher" validate-setup --help 2>/dev/null) || validation_help=''
    if [[ "$cli_help" == *launcher-check* && "$cli_help" == *setup-prompt* &&
          "$cli_help" == *credentials* && "$cli_help" == *credential-probe* &&
          "$credential_help" == *--all-supported* && "$card_help" == *--html* &&
          "$credential_help" == *non-blocking* && "$cli_help" == *serve* &&
          "$validation_help" == *--defer-auth* &&
          "$setup_help" == *install_prompt.zsh* ]]; then
        installed_current=true
    fi
fi
if [[ "$installed_current" == false ]]; then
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
    if [[ "$checkout" == false ]]; then
        # A separate cache avoids invoking an old install's discovery menus or
        # replacing a user's earlier cached checkout and local changes.
        source_dir="$HOME/.cache/smoa/launcher-source-v6"
        if [[ ! -d "$source_dir" ]]; then
            command -v git >/dev/null && git --version >/dev/null ||
                fail 'Git is required. Install the macOS command line tools: xcode-select --install'
            mkdir -p "${source_dir%/*}"
            git clone --depth 1 https://github.com/chirale/smoa.git "$source_dir"
        fi
    fi
    [[ -f "$source_dir/smoa.py" ]] || fail "Incomplete checkout: $source_dir"
    smoa_command=("$python_bin" "$source_dir/smoa.py")
    cli_help=$("${smoa_command[@]}" --help 2>/dev/null) || cli_help=''
    card_help=$("${smoa_command[@]}" launcher-check --help 2>/dev/null) || card_help=''
    credential_help=$("${smoa_command[@]}" credentials --help 2>/dev/null) || credential_help=''
    setup_help=$("${smoa_command[@]}" setup-prompt --help 2>/dev/null) || setup_help=''
    validation_help=$("${smoa_command[@]}" validate-setup --help 2>/dev/null) || validation_help=''
    [[ "$cli_help" == *launcher-check* && "$cli_help" == *setup-prompt* &&
       "$cli_help" == *credentials* && "$cli_help" == *credential-probe* &&
       "$credential_help" == *--all-supported* && "$card_help" == *--html* &&
       "$credential_help" == *non-blocking* && "$cli_help" == *serve* &&
       "$validation_help" == *--defer-auth* &&
       "$setup_help" == *install_prompt.zsh* ]] ||
        fail "This source lacks the current install_prompt.zsh handoff or non-blocking all-services credential setup (--all-supported). Run install_prompt.zsh from an updated clone: $source_dir"
    printf 'SMoA source: %s\n' "$source_dir"
else
    printf 'SMoA runtime: %s\n' "$launcher"
fi

# Choose authentication for every supported service before the assistant handoff.
# This command uses the native Keychain and never prints or exports secret values.
"${smoa_command[@]}" credentials --all-supported --config "$config" --repo "$starting_dir" ||
    fail 'Credential setup is incomplete. Resolve the reported issue locally before continuing.'

# The assistant owns backup, discovery, validation and configuration publication.
# Generating this prompt never edits the configuration or starts inference.
"${smoa_command[@]}" setup-prompt --out "$config" --repo "$starting_dir" --launcher "$launcher_path"
