# SYNTRIX Remote

**A customized Windows x64 edition of [RustDesk](https://github.com/rustdesk/rustdesk), maintained by michele-tn.**

SYNTRIX restores RustDesk's *hide Connection Manager* (hide_cm) behavior, adds a tray-driven Connection Manager and
hides selected controller actions by default. Every release is built from the official RustDesk source plus a public,
reviewable patch, verified automatically and published with checksums and a build report.

[Download](https://github.com/michele-tn/SYNTRIX-Remote-Desktop/releases/latest) ·
[Website](https://michele-tn.github.io/SYNTRIX-Remote-Desktop/) ·
[Build guide](https://michele-tn.github.io/SYNTRIX-Remote-Desktop/hide-cm-guide-en.html) ·
[Maintenance documentation](maintenance/README.md)

## Current release

| | |
| --- | --- |
| Version | **SYNTRIX 1.5.5** (tray-only edition), released 9 December 2026 |
| Upstream base | RustDesk 1.5.5, commit [`c8fcee54`](https://github.com/rustdesk/rustdesk/commit/c8fcee54fa301850cbe22190e0c2dc38ba4f67bf) |
| Platform | Windows 10/11 x64, portable executable (no installation required) |
| Verification | 3/3 hide_cm regression tests, 91 payload files checked, SHA3-256 checksums, manual test over a real remote connection |

## Features

- **hide_cm restored.** When the option is enabled, the Connection Manager window stays hidden during authorized
  sessions and opens on request from the tray icon. Authorization and password requirements are unchanged.
- **No session overlay.** The compact "remote session active" indicator used during earlier development is removed.
- **Controller actions hidden by default.** View camera, Terminal and TCP tunneling (including RDP) are hidden in the
  session toolbar and in the connection menus. Six independent options in *Settings > General > Other* show each
  action again. They build on the options introduced upstream in
  [rustdesk/rustdesk#17442](https://github.com/rustdesk/rustdesk/pull/17442), which RustDesk otherwise enables only
  through RustDesk Pro custom clients.
- **SYNTRIX branding and attribution.** Modifications are credited to michele-tn in the About page and in the
  executable's version information.

## Download and verify

Download `SYNTRIX-1.5.5-x64-portable.exe` (or the ZIP) from the
[latest release](https://github.com/michele-tn/SYNTRIX-Remote-Desktop/releases/latest) and compare its checksum with
the published `.sha3-256` file:

```powershell
(Get-FileHash .\SYNTRIX-1.5.5-x64-portable.exe -Algorithm SHA3_256).Hash
```

`Get-FileHash` supports SHA3-256 on PowerShell 7.4 and later. The `build-verification.json` file of each release
records the hashes of the executable and its main components and the tests that ran. Nothing is installed and no
services are changed.

## Automatic updates

New RustDesk releases are adopted through an automated, verified pipeline:

1. **Daily check.** A GitHub Actions workflow looks for a new stable RustDesk release.
2. **Rebase.** The SYNTRIX patch is applied to the new release with a three-way merge. Conflicts that only affect
   comments or whitespace are resolved automatically; any other conflict stops the update for review.
3. **Safety checks.** The hide_cm logic, the hidden-by-default options, the attribution and every code path able to
   show the Connection Manager are checked before building.
4. **Build and verification.** The toolchain required by upstream is provisioned, the hide_cm regression tests run,
   and the executable, ZIP and checksums are produced and verified.
5. **Report.** The workflow opens an issue: *update ready* (import it with `maintenance\Import-CiUpdate.ps1`) or
   *needs action* (with the reason). Nothing is committed or published automatically.

The same update runs locally with a **double-click on `Update-SYNTRIX.cmd`**. It checks for a newer RustDesk
release and, only if there is one, downloads it, applies every SYNTRIX patch, builds and verifies the new version.
When SYNTRIX is already up to date it says so within seconds. From a terminal, `.\build.ps1 -Auto` does the same.

Repeated updates reuse a persistent build cache and build components in parallel: the update to RustDesk 1.5.5 took
41 minutes, compared with 90 minutes for a build from scratch. See [maintenance/README.md](maintenance/README.md) for
requirements, options and troubleshooting.

## Repository layout

| Path | Contents |
| --- | --- |
| `Update-SYNTRIX.cmd` | One-click update: check, download, patch, build and verify |
| `build.ps1` | Command-line entry point for the automatic update and build |
| `maintenance/` | Update and build scripts, SYNTRIX patch, profile, verified bridge bindings and branding icons |
| `source/` | Complete patched source of the current release (see `source/docs/BASELINE.md`) |
| `release/` | Verified packages, one folder per release; `latest.json` points to the newest |
| `.github/workflows/` | Daily automatic update workflow |
| `index.html`, `hide-cm-guide-en.html` | Project website and build guide (GitHub Pages) |

## Releases

| Release | Upstream | Tag |
| --- | --- | --- |
| SYNTRIX 1.5.5 | RustDesk 1.5.5 | `syntrix-1.5.5-tray-only-20261209` |
| SYNTRIX 1.5.4 | RustDesk 1.5.4 | `syntrix-1.5.4-tray-only-20261207` |
| SYNTRIX 1.5.3 | RustDesk 1.5.3 | `syntrix-1.5.3-tray-only-20261119` |

## Related project

[RustDesk-hide_cm-revert](https://github.com/michele-tn/RustDesk-hide_cm-revert) publishes the standalone update and
patch toolkit used to build SYNTRIX.

## License and attribution

SYNTRIX is an independent distribution based on RustDesk and is not affiliated with or endorsed by the RustDesk
project. RustDesk is licensed under the GNU Affero General Public License v3.0; SYNTRIX modifications and patches by
michele-tn are distributed under the same license. See [LICENCE](LICENCE).
