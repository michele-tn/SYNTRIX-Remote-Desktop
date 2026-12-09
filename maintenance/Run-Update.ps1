# One-click SYNTRIX update, started by Update-SYNTRIX.cmd. Works in both layouts:
#  - SYNTRIX-Remote-Desktop (this file in maintenance\): the new version is stored in release\ and latest.json;
#  - RustDesk-hide_cm-revert toolkit (all files in one folder): the new version is stored in output\.
# 1. Brings the scripts up to date with GitHub (only when it is safe to do so).
# 2. Checks for a newer stable RustDesk release; if there is one: download -> patches -> build -> verification.
# 3. Prints a plain summary: up to date, new version ready, or stopped (with what to do next).
$ErrorActionPreference = 'Stop'
if (Test-Path -LiteralPath (Join-Path $PSScriptRoot '..\build.ps1')) {
    $root = Split-Path $PSScriptRoot -Parent; $toolkit = $false
} elseif (Test-Path -LiteralPath (Join-Path $PSScriptRoot 'Update-Syntrix.ps1')) {
    $root = $PSScriptRoot; $toolkit = $true
} else { throw 'Run this script from the SYNTRIX repository or from the extracted toolkit.' }
$latest = Join-Path $root 'release\latest.json'
$output = Join-Path $root 'output'

function Show($Text, $Color = 'White') { Write-Host $Text -ForegroundColor $Color }
function Newest-Build {
    if ($toolkit) {
        Get-ChildItem -LiteralPath $output -Recurse -Filter 'SYNTRIX-*-x64-portable.exe' -ErrorAction SilentlyContinue |
            Sort-Object LastWriteTime -Descending | Select-Object -First 1
    } elseif (Test-Path -LiteralPath $latest) {
        Get-Item -LiteralPath (Join-Path $root ('release\' + (Get-Content -Raw -LiteralPath $latest | ConvertFrom-Json).artifact))
    }
}
function Version-Of($Exe) { if ($Exe) { $Exe.Name -replace '^SYNTRIX-(.+)-x64-portable\.exe$', '$1' } }

Show "SYNTRIX update - $(Get-Date -Format 'yyyy-MM-dd HH:mm')" Cyan

# The published repositories always hold a single commit that is replaced on every publication, so a plain
# "git pull" cannot work. Reset to GitHub only when nothing local could be lost: a clean working tree and a
# local history of exactly one commit. A toolkit extracted from the ZIP has no .git folder and is left as it is.
if ((Get-Command git -ErrorAction SilentlyContinue) -and (Test-Path -LiteralPath (Join-Path $root '.git'))) {
    $changes = git -C $root status --porcelain
    $commits = git -C $root rev-list --count HEAD
    if (!$changes -and $commits -eq '1') {
        git -C $root fetch --quiet origin main
        if ($LASTEXITCODE -eq 0 -and (git -C $root rev-parse HEAD) -ne (git -C $root rev-parse origin/main)) {
            git -C $root reset --quiet --hard origin/main
            Show 'Scripts updated from GitHub. Restarting with the new version...' Yellow
            & ([Diagnostics.Process]::GetCurrentProcess().MainModule.FileName) -NoProfile -ExecutionPolicy Bypass -File $PSCommandPath @args
            exit $LASTEXITCODE
        }
    } else {
        Show 'Local changes found: the scripts are not synchronized with GitHub.' Yellow
    }
}

$before = Newest-Build
if ($before) { Show "Current SYNTRIX version: $(Version-Of $before)" }
Show 'Checking for a newer RustDesk release...'
Show ''

$started = Get-Date
if ($toolkit) {
    & (Join-Path $root 'Update-Syntrix.ps1') -Channel stable -Variant public -Rebase -Output $output @args
} else {
    & (Join-Path $root 'build.ps1') -Auto @args
}
$code = $LASTEXITCODE
$minutes = [math]::Round(((Get-Date) - $started).TotalMinutes, 1)
$after = Newest-Build

Show ''
Show '============================================================' Cyan
if ($code -ne 0) {
    Show "UPDATE STOPPED after $minutes min. Nothing was published or changed." Red
    Show 'Read the message above. The most common reasons:'
    Show ' - Patch conflict, or hide_cm fixes/options missing: upstream changed the patched code; the patch needs a manual fix.'
    Show ' - New code paths able to show the Connection Manager: review them, then run  Update-SYNTRIX.cmd -AcceptCmSites'
    Show ' - Bridge not available yet: RustDesk has not finished its own build; try again tomorrow.'
    Show "Full logs: $env:LOCALAPPDATA\SyntrixUpdater\logs"
} elseif ($after -and (!$before -or $after.FullName -ne $before.FullName -or $after.LastWriteTime -gt $started)) {
    Show "NEW VERSION READY: SYNTRIX $(Version-Of $after) ($minutes min)" Green
    Show $after.FullName
    Show 'Next: test it with a real remote connection, then publish it.'
    Start-Process explorer.exe -ArgumentList "/select,`"$($after.FullName)`""
} else {
    Show "SYNTRIX IS ALREADY UP TO DATE (version $(Version-Of $after)). Nothing to do." Green
    if ($after) { Show $after.FullName }
}
Show '============================================================' Cyan
exit $code
