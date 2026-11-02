# Native Windows launcher. API keys are entered in the IDE, not this installer.
$KaalAssistInstaller = Join-Path $PSScriptRoot "tools/install.py"
if (Get-Command py -ErrorAction SilentlyContinue) {
    & py -3 $KaalAssistInstaller @args
} elseif (Get-Command python -ErrorAction SilentlyContinue) {
    & python $KaalAssistInstaller @args
} else {
    Write-Error "Kaal Assist needs Python 3.9 or newer. Install Python, then rerun this script."
    exit 1
}
exit $LASTEXITCODE
