#!/bin/zsh
# Standalone macOS launcher. Copy this file to ~/smoa.zsh and run: zsh ~/smoa.zsh
set -eu
set -o pipefail
umask 077

fail() { printf '%s\n' "$*" >&2; exit 1; }

recalibrate=false
rediscover=false
while [[ ${1:-} == --recalibrate || ${1:-} == --rediscover ]]; do
    case "$1" in
        --recalibrate) recalibrate=true ;;
        --rediscover) rediscover=true ;;
    esac
    shift
done
[[ $# -le 1 && ${1:-} != --* ]] || fail 'Usage: zsh ~/smoa.zsh [--recalibrate] [--rediscover] [config.json]'
[[ $(uname -s) == Darwin && $(uname -m) == arm64 ]] ||
    fail 'SMoA requires macOS on Apple Silicon. Use a native arm64 terminal.'
[[ -t 0 && -t 1 ]] || fail 'Run this script in an interactive terminal.'

# Keep the original working directory and the actual launcher invocation for
# the assistant's discovery and final, directly reusable command.
starting_dir=$(pwd -P)
script_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P)
launcher_path="$script_dir/${0##*/}"
config="${1:-$HOME/.config/smoa/mac.json}"
case "$config" in
    /*) ;;
    *) config="$starting_dir/$config" ;;
esac

ask_setup_prompt() {
    printf 'Produce and copy the setup prompt for your preferred assistant? [y/N] > '
    IFS= read -r answer || exit 0
    case "$answer" in
        [yY]|[yY][eE][sS]|[sS]|[sS][iI]|sì|Sì|SÌ) ;;
        *) printf '%s\n' 'Setup stopped.'; exit 0 ;;
    esac
}

# A missing configuration and an explicit rediscovery need just one answer.
# Declining happens before downloads, runtime bootstrap or file creation.
handoff=false
if [[ "$rediscover" == true || ! -f "$config" ]]; then
    ask_setup_prompt
    handoff=true
fi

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
    if [[ "$cli_help" == *launcher-check* && "$cli_help" == *setup-prompt* &&
          "$cli_help" == *credentials* && "$cli_help" == *credential-probe* &&
          "$credential_help" == *--all-supported* && "$card_help" == *--html* ]]; then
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
        source_dir="$HOME/.cache/smoa/launcher-source-v3"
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
    [[ "$cli_help" == *launcher-check* && "$cli_help" == *setup-prompt* &&
       "$cli_help" == *credentials* && "$cli_help" == *credential-probe* &&
       "$credential_help" == *--all-supported* && "$card_help" == *--html* ]] ||
        fail "This source lacks the current all-services credential setup (--all-supported). Run smoa.zsh from an updated clone: $source_dir"
    printf 'SMoA source: %s\n' "$source_dir"
else
    printf 'SMoA runtime: %s\n' "$launcher"
fi

# Collect missing service keys locally before validation or the assistant handoff.
# This command uses the native Keychain and never prints or exports secret values.
"${smoa_command[@]}" credentials --all-supported --config "$config" --repo "$starting_dir" ||
    fail 'Credential setup is incomplete. Resolve the reported issue locally before continuing.'

if [[ "$handoff" == false ]]; then
    # Validation produces findings, never a support interview or another prompt.
    if "${smoa_command[@]}" launcher-check "$config" --html "$config.card.html"; then
        :
    else
        check_status=$?
        [[ "$check_status" == 1 ]] || fail 'The system card could not be generated. Resolve the reported error before continuing.'
        ask_setup_prompt
        handoff=true
    fi
fi
if [[ "$handoff" == true ]]; then
    "${smoa_command[@]}" setup-prompt --out "$config" --repo "$starting_dir" --launcher "$launcher_path"
    exit 0
fi

saved_selection="$config.launcher-selected"
selected=''
if [[ -f "$saved_selection" ]]; then
    IFS= read -r selected < "$saved_selection" || selected=''
fi
if [[ "$recalibrate" == true ]]; then
    printf '%s\n' 'SMoA — recalibration requested.'
elif [[ -n "$selected" && -f "$selected" ]] &&
        cmp -s "$config" "${selected%/*}/source-config.json" &&
        "${smoa_command[@]}" launcher-check --quiet "$selected" --report-for "$config"; then
    printf '%s\n' 'SMoA — welcome back. Reusing your saved configuration and roles.'
else
    if [[ -f "$saved_selection" ]]; then
        printf '%s\n' 'SMoA — configuration changed or saved setup missing or invalid. Setup is required again.'
    else
        printf '%s\n' 'SMoA — first launch. Complete calibration and confirm roles before entering your task.'
    fi
    recalibrate=true
fi

printf '%s\n' \
    'Stop Unsloth Studio and other inference servers before continuing.' \
    'SMoA will start the configured engines itself.' \
    "Configuration: $config"

# A distinct benchmark puts calibration and role selection BEFORE the task prompt.
results_root="$HOME/.local/share/smoa/launcher-runs"
mkdir -p "$results_root"
session_dir=$(mktemp -d "$results_root/session.XXXXXX")
printf 'Results: %s\n' "$session_dir"
if [[ "$recalibrate" == true ]]; then
    cp "$config" "$session_dir/source-config.json"
    "${smoa_command[@]}" benchmark "$config" --out "$session_dir/calibration"
    selected="$session_dir/calibration/selected-config.json"
    [[ -f "$selected" ]] || fail \
        'No confirmed calibration/role mapping. Run again, answer yes to calibration and confirm the mapping.'
    mv "$session_dir/source-config.json" "$session_dir/calibration/source-config.json"
    # Publish only a successfully calibrated, confirmed setup; keep the old one on failure.
    selection_tmp=$(mktemp "$saved_selection.XXXXXX")
    printf '%s\n' "$selected" > "$selection_tmp"
    mv "$selection_tmp" "$saved_selection"
fi

printf '\nInitial prompt > '
IFS= read -r prompt
[[ -n "${prompt//[[:space:]]/}" ]] || fail 'The prompt cannot be empty.'
# Avoid repeating the CLI's role/cycle menus; use the confirmed saved cycles.
printf '%s\n' "$prompt" | "${smoa_command[@]}" run "$selected" --prompt-file - --out "$session_dir/task"
