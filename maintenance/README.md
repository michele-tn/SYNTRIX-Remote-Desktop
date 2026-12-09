# SYNTRIX: update and build

## One-click update

Double-click **`Update-SYNTRIX.cmd`** in the repository root (Windows 10/11 x64). It:

1. synchronizes the scripts with GitHub when the checkout has no local changes;
2. checks for a newer stable RustDesk release, and stops after a few seconds when SYNTRIX is already up to date;
3. otherwise runs `.\build.ps1 -Auto` (below): download, patches, build, verification, new folder in `release\`;
4. ends with a plain summary — *already up to date*, *new version ready* (the EXE is shown in Explorer) or
   *update stopped* (with the reason and what to do).

Options are passed through, for example `Update-SYNTRIX.cmd -AcceptCmSites` or `Update-SYNTRIX.cmd -Force`.
Nothing is committed or published.

## Automatic update to a new RustDesk release

From the repository root, on Windows 10/11 x64:

```powershell
.\build.ps1 -Auto
```

When the newest stable release is already the SYNTRIX baseline, `-Auto` reports *Already up to date* and builds
nothing; add `-Force` to rebuild it.

`-Auto` does the following without naming any version:

1. selects the newest **stable** release of rustdesk/rustdesk (1.5.5, 2.0, …) and its commit;
2. applies the SYNTRIX patch with a three-way merge; conflicts where one side changed only comments or whitespace
   are resolved automatically (the log names each file), any other conflict stops the update; the icons are copied
   from `maintenance/branding/`;
3. checks the hide_cm/tray-only invariants, the six hidden-by-default toolbar and menu options, the michele-tn
   attribution and the code paths able to show the CM;
4. fetches the flutter_rust_bridge bindings from upstream CI: from the release commit or, when missing, from a later
   commit whose codegen inputs are identical; checks that they cover every function of `src/flutter_ffi.rs`;
5. makes it the new baseline: rewrites `syntrix.patch`, `bridge-baseline.zip`, `profile.json`, `source-manifest.json`;
6. provisions the toolchain named by the upstream workflow, runs the hide_cm tests, builds and verifies EXE and ZIP;
7. copies the package to `release/tray-only-<date>/`, updates `release/latest.json` and the `source/` snapshot.

It never commits, pushes or publishes: review with `git status` / `git diff`, test the EXE with a remote session, then
publish. When the selected release already is the baseline, `-Auto` only builds (or reuses the verified build).

GitHub access uses `GITHUB_TOKEN`/`GH_TOKEN` or, when absent, the GitHub CLI login (`gh auth login`) for the duration
of the run only.

### When the update stops

Every stop leaves the checkout in `%LOCALAPPDATA%\SyntrixUpdater\work\…` and the details in `…\logs\*.failure.json`.

- **Patch conflicts** (a change to real code on both sides): in the reported checkout, resolve the listed files keeping the hide_cm logic
  (`shouldShowCm`, `requestConnectionManager`, `syntrix-cm-show-active`, `--cm` spawned with `--hide`, no `is_pro()`),
  `git add` them, regenerate the patch with
  `git diff --cached --binary --full-index -- . ":(exclude)res/icon.ico" ":(exclude)res/tray-icon.ico" ":(exclude)flutter/windows/runner/resources/app_icon.ico"`
  into `maintenance/syntrix.patch`, update **only** `patchSha256` in `profile.json` (`baseCommit` stays unchanged) and
  rerun `.\build.ps1 -Auto`: the new patch applies cleanly and the rebase completes bridge and metadata.
- **CM show paths changed**: the list is printed (file, call, before → after). Check in the checkout that every new call
  respects `shouldShowCm` / `--hide`, then rerun with `.\build.ps1 -Auto -AcceptCmSites`.
- **Bridge not available**: upstream CI has no compatible artifact yet; retry after the next nightly build.
- **Toolchain**: a build or tool installation error needs a fix in `Prepare-Toolchain.ps1`.

## Build cache

Compiled Rust dependencies are kept in `%LOCALAPPDATA%\SyntrixUpdater\cargo-target\<variant>` and linked into each
fresh checkout as `target/`, so an update recompiles only the RustDesk crates and the dependencies that changed instead
of the whole tree (about 690 crates). The Flutter app and the virtual display driver are built in parallel with
the Rust library, whose final optimization phase uses a single core. The cache is cleared automatically when the upstream Rust version changes; delete
the folder to reclaim its space (about 5 GB) or build with `-NoBuildCache` to compile from scratch. Checkouts of
successful builds are removed; checkouts of stopped updates stay for review. Run one update at a time.

## Automatic update on GitHub Actions

The workflow `.github/workflows/syntrix-update.yml` checks every day (05:17 UTC) for a new stable RustDesk release.
When there is one it runs the same `-Auto` update on a Windows runner, reusing the build cache of earlier runs, and
opens an issue:

- **"SYNTRIX update ready"**: built and verified. Import it into a clean, up-to-date checkout with
  `.\maintenance\Import-CiUpdate.ps1 -RunId <run>` (needs the GitHub CLI); the script verifies the executable against
  its report and stages the repository change. Then test with a remote session, commit and publish.
- **"SYNTRIX update needs action"**: the update stopped (see "When the update stops"); the run keeps the logs. Close the
  issue after fixing the cause so that the daily check tries again.

The workflow never commits, publishes or creates releases, and its files are kept for 30 days. It can also be started
by hand from the Actions tab (`force` builds even when the newest release is already the baseline). If downloading
the bridge from rustdesk/rustdesk is refused with the workflow token, add a repository secret `SYNTRIX_UPDATE_TOKEN`
(fine-grained token, read-only access to public repositories). GitHub disables scheduled workflows after 60 days
without repository activity; re-enable it from the Actions tab.

## Other options

```powershell
.\maintenance\Update-Syntrix.ps1
```

The default `auto` channel selects the newest published release, including prereleases and nightly (with `-Auto` the
default is `stable`). For nightly it compares the Windows executable date and derives the commit from the matching
successful x64 CI build, avoiding the possibly stale Git tag.

PowerShell options: `-Plan` only shows the selection; `-Channel stable` excludes prereleases; `-Tag <tag>` picks an
explicit release; `-PrepareOnly` prepares and checks the sources without building; `-Rebase` makes the selected release
the new baseline; `-AcceptCmSites` accepts reviewed changes to the CM show paths; `-StageRelease` copies the verified
package into `release/`; `-NoBuildCache` compiles without the build cache; `-Variant public` or `private` selects a variant. Python exposes the equivalent options
`--plan`, `--channel`, `--tag`, `--prepare-only`, `--rebase`, `--accept-cm-sites`, `--stage-release`, `--no-build-cache`, `--variant`.

PowerShell provisions Python when missing. The pipeline provisions Git, Rust, Flutter, Visual Studio Build
Tools/C++/Windows SDK, vcpkg and native/Python dependencies as defined by the upstream workflow. Downloads are verified
through official hashes or Authenticode signatures. Visual Studio may require administrator rights or a restart; in that
case the script stops and must be run again after the restart. The generated bridge bindings are taken from CI
artifacts and verified; the code generator is not run.

The customizations comprise SYNTRIX branding, attribution of the modifications to michele-tn (About page and executable
properties) and the restored hide_cm: during authorized sessions the Connection Manager window stays hidden when
configured and opens on request from the tray. The compact indicator is removed. The required authorization prompts
remain in place. On the controlling side View camera, Terminal and TCP tunneling (with RDP) are hidden by default, both
in the session toolbar and in the connection menus; six separate boxes in Settings > General > Other show each one again
(local options `hide-toolbar-view-camera`, `hide-toolbar-terminal`, `hide-toolbar-tcp-tunneling`,
`hide-view-camera-menu`, `hide-terminal-menu`, `hide-tcp-tunneling-menu`; `N` shows the action).

Cache, temporary sources, logs and executables live in `%LOCALAPPDATA%\SyntrixUpdater`; the tools in
`%USERPROFILE%\.syntrix-toolchain`. The `build-verification.json` report records the actual number of hide_cm tests run.
RustDesk is not installed and no services or tray are restarted. The automatic checks do not replace a manual test with
a remote session (`manualRemoteSessionTested` stays `false`).
