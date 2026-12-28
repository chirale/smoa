# Run from a native PowerShell terminal. No administrator privileges required.
$ErrorActionPreference = 'Stop'
if ($args.Count) { throw 'Run install_prompt.ps1 without arguments.' }
if ([Console]::IsInputRedirected -or [Console]::IsOutputRedirected) {
    throw 'Run this script in an interactive terminal.'
}
Write-Host 'Setup downloads SMoA and Python (via uv) only if needed.'
$answer = Read-Host 'Install Filegnos if missing, start its local service if needed and use its existing index to find AI applications and models for the SMoA setup prompt? [y/N]'
if (-not $answer -or $answer -notmatch '^(y(es)?|s(i|\u00ec)?)$') { Write-Host 'Setup stopped.'; exit 0 }

if ($PWD.Provider.Name -ne 'FileSystem') { throw 'Run setup from a filesystem directory.' }
$repo = $PWD.Path
$source = $PSScriptRoot
if (-not (Test-Path -LiteralPath (Join-Path $source 'smoa.py') -PathType Leaf)) {
    $source = Join-Path $HOME '.cache/smoa/launcher-source-v11'
    if (-not (Test-Path -LiteralPath $source)) {
        if (-not (Get-Command git -CommandType Application -ErrorAction SilentlyContinue)) {
            throw 'Git is required to download SMoA.'
        }
        [void][IO.Directory]::CreateDirectory((Split-Path -Parent $source))
        & git clone --depth 1 https://github.com/chirale/smoa.git $source
        if ($LASTEXITCODE) { exit $LASTEXITCODE }
    }
}
$entry = Join-Path $source 'smoa.py'
$probe = Join-Path $source 'filegnos_setup.py'
if (-not (Test-Path -LiteralPath $entry -PathType Leaf) -or -not (Test-Path -LiteralPath $probe -PathType Leaf)) {
    throw "Incomplete SMoA checkout at $source"
}
Write-Host "Using SMoA from $source"

$python = $null
foreach ($name in 'python', 'py', 'python3') {
    $cmd = Get-Command $name -CommandType Application -ErrorAction SilentlyContinue |
        Where-Object { $_.Source -notlike '*\Microsoft\WindowsApps\python*.exe' } |
        Select-Object -First 1
    if (-not $cmd) { continue }
    $candidate = & $cmd.Source -B -P $probe --launcher-python --json
    if ($LASTEXITCODE -eq 0 -and $candidate) {
        $python = ConvertFrom-Json -InputObject $candidate
        break
    }
}
if (-not $python) {
    $uv = (Get-Command uv -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1).Source
    if (-not $uv) {
        $uv = Join-Path $HOME '.local/bin/uv.exe'
        if (-not (Test-Path -LiteralPath $uv -PathType Leaf)) {
            $installer = Join-Path ([IO.Path]::GetTempPath()) ("smoa-uv-" + [guid]::NewGuid() + ".ps1")
            $previous = $env:UV_NO_MODIFY_PATH
            try {
                Invoke-WebRequest -UseBasicParsing -Uri https://astral.sh/uv/install.ps1 -OutFile $installer
                $env:UV_NO_MODIFY_PATH = '1'
                & $installer
            } finally {
                $env:UV_NO_MODIFY_PATH = $previous
                Remove-Item -LiteralPath $installer -Force -ErrorAction SilentlyContinue
            }
        }
    }
    & $uv python install 3.14
    if ($LASTEXITCODE) { exit $LASTEXITCODE }
    $python = & $uv python find --managed-python 3.14
    if ($LASTEXITCODE) { exit $LASTEXITCODE }
}
& $python -B $entry prepare-setup --repo $repo --launcher $PSCommandPath
exit $LASTEXITCODE
