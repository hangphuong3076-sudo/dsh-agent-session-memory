param(
    [string]$Python = 'python',
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$Rest
)
$ErrorActionPreference = 'Stop'
# The cross-platform installer now owns the lock and install-state.json. Keeping one implementation
# means a manual PowerShell run gets the same progress, stale-lock handling and mutual exclusion.
$installer = Join-Path $PSScriptRoot 'install-minilm.py'
if ($Rest) {
    & $Python -B -X utf8 $installer --python $Python @Rest
} else {
    & $Python -B -X utf8 $installer --python $Python
}
exit $LASTEXITCODE
