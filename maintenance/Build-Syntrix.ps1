[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$Source,
    [Parameter(Mandatory)][string]$ToolchainRoot,
    [Parameter(Mandatory)][string]$Output,
    [ValidateSet('public','private')][string]$Variant,
    [string]$Python = 'python',
    # Persistent Cargo target directory reused by every build; empty disables the cache (cold build).
    [string]$CargoCache
)
$ErrorActionPreference = 'Stop'
if ($env:OS -ne 'Windows_NT' -or ![Environment]::Is64BitProcess) { throw 'Windows x64 build host required.' }
function Run([string]$Tool, [string[]]$Arguments) {
    Write-Host "> $Tool $($Arguments -join ' ')"
    $previous = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
    try { & $Tool @Arguments; $code = $LASTEXITCODE }
    finally { $ErrorActionPreference = $previous }
    if ($code -ne 0) { throw "$Tool failed with exit code $code." }
}
function Start-Background([string]$Name, [string]$Tool, [string[]]$Arguments, [string]$Directory) {
    # The child inherits this process's environment (PATH, CARGO_TARGET_DIR, CL, ...) as it is right now.
    Write-Host "> (in parallel: $Name) $Tool $($Arguments -join ' ')"
    $stem = Join-Path ([IO.Path]::GetTempPath()) ('syntrix-' + [guid]::NewGuid().ToString('N'))
    $process = Start-Process -FilePath 'cmd.exe' -ArgumentList (@('/d','/c',$Tool) + $Arguments) -WorkingDirectory $Directory -NoNewWindow -PassThru -RedirectStandardOutput ($stem + '.out') -RedirectStandardError ($stem + '.err')
    $null = $process.Handle  # keeps the exit code readable after the process ends
    [pscustomobject]@{ Name = $Name; Process = $process; Stem = $stem }
}
function Wait-Background($Job) {
    $Job.Process.WaitForExit()
    foreach ($stream in '.out','.err') {
        $file = $Job.Stem + $stream
        if (Test-Path -LiteralPath $file) { Get-Content -LiteralPath $file | ForEach-Object { Write-Host $_ }; Remove-Item -LiteralPath $file }
    }
    Write-Host "($($Job.Name) finished with exit code $($Job.Process.ExitCode))"
    return $Job.Process.ExitCode
}
function Map-ShortPath([string]$Path) {
    if ($Path.Length -le 3) { return $Path }
    $letter = @('Z','W','V','U','T','R','Q','P','O','N') | Where-Object { !(Test-Path ($_ + ':/')) } | Select-Object -First 1
    if (!$letter) { throw 'Two free drive letters are needed for short build paths.' }
    Run subst.exe @(($letter + ':'),$Path)
    $script:mappings += ($letter + ':')
    return ($letter + ':/')
}
$sourcePhysical = [IO.Path]::GetFullPath($Source)
$toolchainPhysical = [IO.Path]::GetFullPath($ToolchainRoot)
$outputPhysical = [IO.Path]::GetFullPath($Output)
$null = New-Item -ItemType Directory -Force -Path $toolchainPhysical,$outputPhysical
$script:mappings = @()
$previousLocation = Get-Location
try {
    $shortTools = Map-ShortPath $toolchainPhysical
    $shortSource = Map-ShortPath $sourcePhysical
    & (Join-Path $PSScriptRoot 'Prepare-Toolchain.ps1') -Source $shortSource -ToolchainRoot $shortTools -Python $Python
    if (!$env:SYNTRIX_FLUTTER) { throw 'Toolchain preparation failed.' }
    Set-Location -LiteralPath $shortSource
    $version = (& $Python -c 'import tomllib; print(tomllib.load(open("Cargo.toml","rb"))["package"]["version"])' | Out-String).Trim()
    if ($LASTEXITCODE -ne 0 -or $version -notmatch '^\d+\.\d+\.\d+(?:[-+][A-Za-z0-9.-]+)?$') { throw 'Invalid source package version.' }
    $packerManifest = Join-Path $shortSource 'libs/portable/Cargo.toml'
    $packerText = [IO.File]::ReadAllText($packerManifest)
    $packerText = [regex]::Replace($packerText, '(?m)^OriginalFilename\s*=\s*"SYNTRIX-[^"]+"', ('OriginalFilename = "SYNTRIX-' + $version + '-x64-portable.exe"'))
    [IO.File]::WriteAllText($packerManifest,$packerText)
    Run $Python @('-c','from pathlib import Path; from datetime import datetime,timezone; import sys; Path("src/version.rs").write_text("pub const VERSION: &str = "+chr(34)+sys.argv[1]+chr(34)+";\n#[allow(dead_code)]\npub const BUILD_DATE: &str = "+chr(34)+datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")+chr(34)+";\n",encoding="utf-8")',$version)
    if ($CargoCache) {
        # Reuse compiled dependencies across releases: link the checkout's target/ to the persistent cache.
        # Paths seen by the compiler stay <source>/target, exactly as in a cold build.
        $cachePhysical = [IO.Path]::GetFullPath($CargoCache)
        $rustc = (& rustc -V | Out-String).Trim()
        $stamp = Join-Path $cachePhysical 'syntrix-rustc.txt'
        if ((Test-Path -LiteralPath $cachePhysical) -and (!(Test-Path -LiteralPath $stamp) -or [IO.File]::ReadAllText($stamp).Trim() -cne $rustc)) {
            Write-Host "Rust toolchain changed ($rustc): clearing the build cache $cachePhysical"
            Remove-Item -LiteralPath $cachePhysical -Recurse -Force
        }
        $null = New-Item -ItemType Directory -Force -Path $cachePhysical
        [IO.File]::WriteAllText($stamp, $rustc)
        $link = Join-Path $sourcePhysical 'target'
        if (Test-Path -LiteralPath $link) { throw "The checkout already contains target/: $link" }
        $null = New-Item -ItemType Junction -Path $link -Target $cachePhysical
        Write-Host "Build cache: $cachePhysical"
        # Compressed bundle files for the portable packer, reused while unchanged (see pack_portable.py).
        $env:SYNTRIX_BROTLI_CACHE = Join-Path (Split-Path $cachePhysical) 'brotli'
    }
    $env:CARGO_TARGET_DIR = Join-Path $shortSource 'target'
    Push-Location flutter
    try {
        Run $env:SYNTRIX_FLUTTER @('pub','get','--enforce-lockfile')
        $testFile = 'test/hide_cm_visibility_test.dart'
        Write-Host "> $env:SYNTRIX_FLUTTER test --no-pub --reporter expanded $testFile"
        $previous = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
        try {
            $testLines = @(& $env:SYNTRIX_FLUTTER test --no-pub --reporter expanded $testFile 2>&1 | ForEach-Object { $line = "$_"; Write-Host $line; $line })
            $code = $LASTEXITCODE
        } finally { $ErrorActionPreference = $previous }
        if ($code -ne 0) { throw "hide_cm regression tests failed with exit code $code." }
        # Report the number of tests that really ran, and require every declared test to have passed.
        $summary = ($testLines -join "`n") -replace "\x1b\[[0-9;]*m", ''
        $passed = [regex]::Matches($summary, '\+(\d+)(?: ~\d+)?: All tests passed!')
        if ($passed.Count -eq 0) { throw 'Cannot read the hide_cm test result.' }
        $testsPassed = [int]$passed[$passed.Count - 1].Groups[1].Value
        $declared = [regex]::Matches([IO.File]::ReadAllText((Resolve-Path $testFile)), '(?m)^\s*test(?:Widgets)?\(').Count
        if ($testsPassed -lt 1 -or $testsPassed -ne $declared) { throw "hide_cm tests: $testsPassed passed, $declared declared." }
    } finally { Pop-Location }
    # The Flutter app and the virtual display driver do not need the Rust library, whose final LTO phase runs on a
    # single core: build all three at once. CMake installs whatever librustdesk.dll exists when Flutter finishes;
    # the library built here is copied over it below. The driver has its own cached target directory.
    $includes = @(Get-ChildItem 'flutter/windows/flutter/ephemeral/.plugin_symlinks' | ForEach-Object {
        $windows = Join-Path $_.Target 'windows'
        if (Test-Path -LiteralPath $windows) { '/I"' + $windows + '"'; '/I"' + (Join-Path $windows 'include') + '"' }
    })
    $env:CL = ($includes -join ' ') + ' ' + $env:CL
    $coreLibrary = Join-Path $env:CARGO_TARGET_DIR 'release/librustdesk.dll'
    $null = New-Item -ItemType Directory -Force -Path (Split-Path $coreLibrary)
    if (!(Test-Path -LiteralPath $coreLibrary)) { [IO.File]::WriteAllBytes($coreLibrary, [byte[]]@()) }
    $flutterBuild = @('build','windows','--release','--no-pub')
    $flutterJob = Start-Background 'Flutter app' $env:SYNTRIX_FLUTTER $flutterBuild (Join-Path $shortSource 'flutter')
    $libraryTarget = $env:CARGO_TARGET_DIR
    $driverTarget = Join-Path $shortSource 'target/virtual-display'
    $env:CARGO_TARGET_DIR = $driverTarget
    try { $driverJob = Start-Background 'virtual display driver' 'cargo' @('build','--locked','--release','--manifest-path','libs/virtual_display/dylib/Cargo.toml') $shortSource }
    finally { $env:CARGO_TARGET_DIR = $libraryTarget }
    try {
        Run cargo @('build','--locked','--release','--features','hwcodec,vram,flutter','--lib')
    } finally {
        $driverCode = Wait-Background $driverJob
        $flutterCode = Wait-Background $flutterJob
    }
    if ($driverCode -ne 0) { throw "Virtual display driver build failed with exit code $driverCode." }
    if ($flutterCode -ne 0) {
        # A rare overlap with Cargo replacing librustdesk.dll can fail CMake's install copy; retry once alone.
        Write-Host 'Flutter build failed while running in parallel; retrying on its own.'
        Push-Location flutter
        try { Run $env:SYNTRIX_FLUTTER $flutterBuild } finally { Pop-Location }
    }
    $bundle = Join-Path $shortSource 'flutter/build/windows/x64/runner/Release'
    Copy-Item -LiteralPath (Join-Path $env:CARGO_TARGET_DIR 'release/librustdesk.dll') -Destination $bundle -Force
    Copy-Item -LiteralPath (Join-Path $driverTarget 'release/deps/dylib_virtual_display.dll') -Destination $bundle -Force
    $runner = Join-Path $bundle 'rustdesk.exe'
    $reportedVersion = (& $runner --version | Out-String).Trim()
    if ($LASTEXITCODE -ne 0 -or $reportedVersion -cne $version) { throw "Runtime version mismatch: $reportedVersion vs $version" }
    $verifier = Join-Path $PSScriptRoot 'verify_artifacts.py'
    if ($Variant -eq 'public') {
        Run $Python @($verifier,'normalize',(Join-Path $bundle 'librustdesk.dll'),'--prefix',$sourcePhysical,'--prefix',$toolchainPhysical,'--prefix',$env:USERPROFILE)
    }
    $env:CARGO_TARGET_DIR = Join-Path $shortSource 'target/portable-packer'
    Push-Location libs/portable
    try {
        Run $Python @((Join-Path $PSScriptRoot 'pack_portable.py'),'generate.py','--folder',$bundle,'--output',(Get-Location).Path,'--executable',$runner,'--target','x86_64-pc-windows-msvc')
    } finally { Pop-Location }
    $packed = Join-Path $env:CARGO_TARGET_DIR 'x86_64-pc-windows-msvc/release/rustdesk-portable-packer.exe'
    $artifact = Join-Path $outputPhysical ('SYNTRIX-' + $version + '-x64-portable.exe')
    Copy-Item -LiteralPath $packed -Destination $artifact -Force
    Run $Python @($verifier,'publish','--source',$shortSource,'--artifact',$artifact,'--version',$version,'--variant',$Variant,'--output',$outputPhysical,'--tests-passed',$testsPassed)
} finally {
    Set-Location -LiteralPath $previousLocation.Path
    # Flutter's plugin links point into the toolchain through the short drive; once it is unmapped Windows can
    # no longer open or delete them. Remove the links now (flutter pub get recreates them), never their targets.
    Get-ChildItem -LiteralPath (Join-Path $sourcePhysical 'flutter') -Directory -ErrorAction SilentlyContinue | ForEach-Object {
        $links = Join-Path $_.FullName 'flutter/ephemeral/.plugin_symlinks'
        if (Test-Path -LiteralPath $links) {
            Get-ChildItem -LiteralPath $links -Force | Where-Object { $_.LinkType } | ForEach-Object { [IO.Directory]::Delete($_.FullName, $false) }
        }
    }
    foreach ($drive in $script:mappings) { & subst.exe $drive /D }
}
