# Bring an update built by the "SYNTRIX automatic update" workflow into this checkout: download the run's files,
# check the executable against its report, apply the repository change. Commits and publishes nothing.
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$RunId,
    [string]$Repository = 'michele-tn/SYNTRIX-Remote-Desktop'
)
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
if (!(Get-Command gh -ErrorAction SilentlyContinue)) { throw 'The GitHub CLI (gh) is required: https://cli.github.com' }
if (git -C $root status --porcelain) { throw "The checkout has uncommitted changes; commit or stash them first: $root" }
$download = Join-Path ([IO.Path]::GetTempPath()) ('syntrix-update-' + $RunId)
if (Test-Path -LiteralPath $download) { Remove-Item -LiteralPath $download -Recurse -Force }
& gh run download $RunId -R $Repository -n syntrix-update -D $download
if ($LASTEXITCODE -ne 0) { throw "Cannot download the files of run $RunId (they are kept for 30 days)." }
try {
    $latest = Get-Content -LiteralPath (Join-Path $download 'latest.json') -Raw | ConvertFrom-Json
    $exe = Join-Path $download (Split-Path $latest.artifact -Leaf)
    if ((Get-FileHash -LiteralPath $exe -Algorithm SHA256).Hash -ne $latest.sha256) { throw 'The downloaded executable does not match its report.' }
    $patch = Join-Path $download 'syntrix-repo-update.patch'
    & git -C $root apply --check --binary $patch
    if ($LASTEXITCODE -ne 0) { throw 'The repository change does not apply to this checkout (is it up to date?).' }
    & git -C $root apply --index --binary $patch
    if ($LASTEXITCODE -ne 0) { throw 'Applying the repository change failed.' }
    $staged = Join-Path $root ('release/' + $latest.artifact)
    if ((Get-FileHash -LiteralPath $staged -Algorithm SHA256).Hash -ne $latest.sha256) { throw "The staged executable differs from the verified one: $staged" }
    Write-Host "Imported SYNTRIX $($latest.version): $staged"
    Write-Host 'Review with git status / git diff --cached, test the executable with a remote session, then commit and publish.'
} finally {
    Remove-Item -LiteralPath $download -Recurse -Force -ErrorAction SilentlyContinue
}
