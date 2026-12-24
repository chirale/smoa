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

# Preserve the caller's working directory: it may be the target Git project.
# Keep the caller's active virtual environment and version-manager choices first.
# Add fallback locations without sourcing or changing shell configuration.
export PATH="$PATH:${ASDF_DATA_DIR:-$HOME/.asdf}/shims:$HOME/.local/bin:/opt/homebrew/bin"
command -v git >/dev/null && git --version >/dev/null ||
    fail 'Git is required. Install the macOS command line tools: xcode-select --install'

launcher="$HOME/.local/bin/smoa"
script_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
checkout=false
if [[ -f "$script_dir/smoa.py" ]]; then
    checkout=true
    source_dir="$script_dir"
fi
smoa_command=("$launcher")
config="${1:-$HOME/.config/smoa/mac.json}"
if [[ $# -eq 1 && ! -f "$config" ]]; then
    fail "Configuration not found: $config"
fi
config_was_present=false
[[ ! -f "$config" ]] || config_was_present=true
if [[ "$checkout" == true || ! -x "$launcher" || ( ! -f "$config" && "$rediscover" == false ) ]]; then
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

    if [[ "$checkout" == true ]]; then
        # A launcher inside a clone must run that clone, including local fixes.
        # Do not replace a separately installed application merely to use it.
        smoa_command=("$python_bin" "$source_dir/smoa.py")
        printf 'SMoA source: %s\n' "$source_dir"
    else
        source_dir="$HOME/.cache/smoa/launcher-source"
        if [[ ! -d "$source_dir" ]]; then
            mkdir -p "${source_dir%/*}"
            git clone --depth 1 https://github.com/chirale/smoa.git "$source_dir"
        fi
    fi
    [[ -f "$source_dir/smoa.py" ]] || fail "Incomplete checkout: $source_dir"
    if [[ "$checkout" == true && ! -f "$config" && "$rediscover" == false ]]; then
        "${smoa_command[@]}" discover --out "$config"
    elif [[ "$checkout" == false && "$rediscover" == true ]]; then
        # Discovery can run from the cached source without creating a second
        # configuration through install first.
        smoa_command=("$python_bin" "$source_dir/smoa.py")
    elif [[ "$checkout" == false ]]; then
        "$python_bin" "$source_dir/smoa.py" install
    fi
    # Choosing cancel in the installer is successful, but must not start a run.
    [[ "$rediscover" == true || -f "$config" ]] || exit 0
    [[ "$checkout" == true || "$rediscover" == true || -x "$launcher" ]] || exit 0
fi

if [[ "$rediscover" == false && "$config_was_present" == true ]] &&
        grep -q '"schema": "smoa-scaffold-v1"' "$config"; then
    "${smoa_command[@]}" discover --assistant-setup --out "$config"
    exit 0
fi

if [[ "$rediscover" == true ]]; then
    config_root="$HOME/.config/smoa"
    mkdir -p "$config_root"
    rediscovery_dir=$(mktemp -d "$config_root/rediscovery.XXXXXX")
    config="$rediscovery_dir/mac.json"
    printf 'Rediscovering into %s. Existing configurations are preserved.\n' "$config"
    "${smoa_command[@]}" discover --out "$config"
    [[ -f "$config" ]] || exit 0
    printf 'Reuse this configuration: zsh %q %q\n' "$script_dir/${0##*/}" "$config"
elif [[ "$config_was_present" == true ]] && grep -q 'CHANGE_' "$config"; then
    # Show a shareable code even if the user declines recovery. Older installed
    # CLIs may not have diagnose; they must not consume the confirmation input
    # or prevent the existing recovery path from running.
    "${smoa_command[@]}" diagnose "$config" </dev/null || true
    printf 'Incomplete draft configuration: %s\nRediscover and replace this draft? [y/N] > ' "$config"
    IFS= read -r replace_draft || exit 0
    case "$replace_draft" in
        [yY]|[yY][eE][sS]) ;;
        *) printf '%s\n' 'Existing configuration preserved. Setup stopped.'; exit 0 ;;
    esac
    config_dir=$(CDPATH= cd -- "$(dirname -- "$config")" && pwd)
    recovery_dir=$(mktemp -d "$config_dir/recovery.XXXXXX")
    "${smoa_command[@]}" discover --out "$recovery_dir/mac.json"
    # Cancellation or discovery failure must leave the original draft intact.
    [[ -f "$recovery_dir/mac.json" ]] || exit 0
    if grep -q '"schema": "smoa-scaffold-v1"' "$recovery_dir/mac.json"; then
        printf 'Assistant setup is pending in: %s\nExisting configuration preserved.\n' "$recovery_dir/mac.json"
        exit 0
    fi
    [[ -f "$recovery_dir/mac.discovery.json" ]] || fail 'Discovery did not produce its report. Existing configuration preserved.'
    config_name="${config##*/}"
    config_stem="${config_name%.*}"
    [[ -n "$config_stem" ]] || config_stem="$config_name"
    discovery_report="$config_dir/$config_stem.discovery.json"
    cp "$config" "$recovery_dir/original-config.json"
    if [[ -f "$discovery_report" ]]; then
        cp "$discovery_report" "$recovery_dir/original-discovery.json"
    fi
    mv "$recovery_dir/mac.json" "$config"
    mv "$recovery_dir/mac.discovery.json" "$discovery_report"
    printf 'Configuration refreshed: %s\nPrevious configuration backed up in: %s\n' "$config" "$recovery_dir"
fi

# A fresh or separately rediscovered draft can still be incomplete. Stop here
# so the discovery code remains the last diagnostic instead of being replaced
# by a less specific placeholder error from benchmark.
if grep -q 'CHANGE_' "$config"; then
    if grep -q '"schema": "smoa-scaffold-v1"' "$config"; then
        printf 'Environment ready. Complete installation in your assistant, then return to this terminal.\nConfiguration: %s\n' "$config"
    else
        printf 'The new draft is still incomplete. Review %s before continuing.\n' "$config"
    fi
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
        cmp -s "$config" "${selected%/*}/source-config.json"; then
    printf '%s\n' 'SMoA — welcome back. Reusing your saved configuration and roles.'
else
    if [[ -f "$saved_selection" ]]; then
        printf '%s\n' 'SMoA — configuration changed or saved setup missing. Setup is required again.'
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
# Do not confuse probe (service checks) with benchmark (calibration).
results_root="$HOME/.local/share/smoa/launcher-runs"
mkdir -p "$results_root"
session_dir=$(mktemp -d "$results_root/session.XXXXXX")
printf 'Results: %s\n' "$session_dir"
if [[ "$recalibrate" == true ]]; then
    # Keep a snapshot to detect edits to the source configuration on later launches.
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
# The launcher already collected the prompt and confirmed roles. Supplying stdin
# avoids repeating the CLI's interactive role/cycle menus; saved cycles are used.
printf '%s\n' "$prompt" | "${smoa_command[@]}" run "$selected" --prompt-file - --out "$session_dir/task"
