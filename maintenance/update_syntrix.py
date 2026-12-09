"""Resolve upstream releases, rebase the SYNTRIX patch, build and stage Windows x64 packages.

Nothing here names an upstream version: the release, its commit and its version are discovered,
and every step that cannot be decided automatically stops with a reason instead of guessing.
"""
from __future__ import annotations

import argparse
import asyncio
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tomllib
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zipfile

ROOT = Path(__file__).resolve().parent
API = "https://api.github.com/repos/rustdesk/rustdesk"
SHA = re.compile(r"^[0-9a-f]{40}$")
BRIDGE_FILES = {
    "src/bridge_generated.rs", "src/bridge_generated.io.rs",
    "flutter/lib/generated_bridge.dart", "flutter/lib/generated_bridge.freezed.dart",
    "flutter/macos/Runner/bridge_generated.h", "flutter/ios/Runner/bridge_generated.h",
}
# Inputs of upstream's bridge codegen job: a CI bridge built on another commit is reused only when
# none of these differ from the selected commit.
BRIDGE_INPUTS = {"src/flutter_ffi.rs", ".github/workflows/bridge.yml", "Cargo.lock",
                 "flutter/pubspec.yaml", "flutter/pubspec.lock"}
BRIDGE_SEARCH_LIMIT = 20
# Files in which showing a window means showing the connection manager.
CM_WINDOW_FILES = {"flutter/lib/main.dart", "flutter/lib/models/server_model.dart",
                   "flutter/lib/models/chat_model.dart", "flutter/lib/desktop/pages/server_page.dart"}
HIDE_CM_TEST = "flutter/test/hide_cm_visibility_test.dart"
ATTRIBUTION = "michele-tn"
# Controller actions SYNTRIX hides by default; each has its own toggle in Settings > General > Other.
HIDDEN_ACTION_OPTIONS = ("hide-toolbar-view-camera", "hide-toolbar-terminal", "hide-toolbar-tcp-tunneling",
                         "hide-view-camera-menu", "hide-terminal-menu", "hide-tcp-tunneling-menu")


class UpdateError(RuntimeError):
    """An update stopped before publishing an unverified build."""


class SafeRedirect(urllib.request.HTTPRedirectHandler):
    """Never forward GitHub credentials to an artifact storage host."""

    def redirect_request(self, request, response, code, message, headers, new_url):
        redirected = super().redirect_request(request, response, code, message, headers, new_url)
        if redirected and urllib.parse.urlparse(request.full_url).netloc != urllib.parse.urlparse(new_url).netloc:
            redirected.remove_header("Authorization")
        return redirected


def github_token() -> str:
    """Read the optional API token without placing it in commands or reports."""
    return os.environ.get("GITHUB_TOKEN", os.environ.get("GH_TOKEN", ""))


def default_cache() -> Path:
    """Keep checkouts and compilers outside the project being maintained."""
    return Path(os.environ.get("LOCALAPPDATA", str(Path.home() / ".cache"))) / "SyntrixUpdater"


def digest(path: Path) -> str:
    """Hash a file without loading archives into memory."""
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def read_json(path: Path) -> dict:
    """Read a local manifest, including PowerShell UTF-8 BOM output."""
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write_json(path: Path, data: dict) -> None:
    """Atomically publish a report after its operation completed."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".partial")
    temporary.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def api_sync(endpoint: str) -> dict | list:
    """Request public upstream metadata over HTTPS."""
    headers = {"User-Agent": "SYNTRIX-Updater", "Accept": "application/vnd.github+json"}
    if github_token():
        headers["Authorization"] = "Bearer " + github_token()
    try:
        with urllib.request.urlopen(urllib.request.Request(API + "/" + endpoint, headers=headers), timeout=60) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        raise UpdateError(f"GitHub API HTTP {error.code}: {endpoint}. GITHUB_TOKEN can increase the API limit.") from error


async def api(endpoint: str) -> dict | list:
    """Keep metadata requests outside the orchestration event loop."""
    return await asyncio.to_thread(api_sync, endpoint)


def release_date(release: dict) -> str:
    """Rolling nightly dates come from Windows x64 assets, not Android uploads."""
    if release["tag_name"].lower() == "nightly":
        dates = [a["updated_at"] for a in release.get("assets", [])
                 if re.search(r"x86_64(?:-portable)?\.exe$", a["name"], re.I)]
        return max(dates, default="")
    return release.get("published_at") or release.get("created_at") or ""


def choose_release(releases: list[dict], channel: str) -> dict:
    """Choose a published release without hard-coding a version or nightly."""
    candidates = [r for r in releases if not r.get("draft")]
    if channel == "stable":
        candidates = [r for r in candidates if not r.get("prerelease") and r["tag_name"].lower() != "nightly"]
    elif channel == "nightly":
        candidates = [r for r in candidates if r["tag_name"].lower() == "nightly"]
    candidates = [r for r in candidates if release_date(r)]
    if not candidates:
        raise UpdateError(f"No published release available for channel {channel}")
    return max(candidates, key=release_date)


def matching_windows_job(jobs: list[dict], asset_date: str) -> bool:
    """Accept a successful x64 job even when another architecture failed."""
    moment = datetime.fromisoformat(asset_date.replace("Z", "+00:00"))
    for job in jobs:
        if "x86_64-pc-windows-msvc" not in job.get("name", "") or job.get("conclusion") != "success":
            continue
        if not job.get("started_at") or not job.get("completed_at"):
            continue
        start = datetime.fromisoformat(job["started_at"].replace("Z", "+00:00"))
        end = datetime.fromisoformat(job["completed_at"].replace("Z", "+00:00"))
        if start <= moment <= end:
            return True
    return False


async def resolve_release(channel: str, tag: str | None) -> dict:
    """Resolve a source SHA; the rolling nightly tag itself can be stale."""
    if tag:
        release = await api("releases/tags/" + urllib.parse.quote(tag, safe=""))
    else:
        releases = []
        for page in range(1, 11):
            batch = await api(f"releases?per_page=100&page={page}")
            releases.extend(batch)
            if len(batch) < 100:
                break
        release = choose_release(releases, channel)
    result = {"tag": release["tag_name"], "releaseId": release["id"],
              "releaseUrl": release["html_url"], "published": release_date(release),
              "prerelease": release.get("prerelease", False)}
    if release["tag_name"].lower() == "nightly":
        for page in range(1, 6):
            runs = await api(f"actions/workflows/flutter-nightly.yml/runs?per_page=100&page={page}")
            for run in runs["workflow_runs"]:
                if run["status"] != "completed" or run.get("head_repository", {}).get("full_name") != "rustdesk/rustdesk":
                    continue
                if run["created_at"] > result["published"] or run["updated_at"] < result["published"]:
                    continue
                jobs = await api(f"actions/runs/{run['id']}/jobs?per_page=100")
                if matching_windows_job(jobs["jobs"], result["published"]):
                    result.update(commit=run["head_sha"], runId=run["id"])
                    break
            if "commit" in result or len(runs["workflow_runs"]) < 100:
                break
        if "commit" not in result:
            raise UpdateError("Cannot map the nightly Windows asset to a successful x64 workflow job; refusing the stale nightly Git tag.")
    else:
        commit = await api("commits/" + urllib.parse.quote(result["tag"], safe=""))
        result["commit"] = commit["sha"]
    if not SHA.fullmatch(result["commit"]):
        raise UpdateError("Upstream returned an invalid source commit")
    return result


def download_sync(url: str, destination: Path, expected: str, authenticated: bool = False) -> None:
    """Only accept complete archives matching the upstream SHA-256 digest."""
    if not re.fullmatch(r"[0-9a-fA-F]{64}", expected):
        raise UpdateError("A SHA-256 digest is required for downloads")
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists() and digest(destination) == expected.lower():
        return
    headers = {"User-Agent": "SYNTRIX-Updater"}
    if authenticated and github_token():
        headers["Authorization"] = "Bearer " + github_token()
    temporary = destination.with_suffix(destination.suffix + ".partial")
    opener = urllib.request.build_opener(SafeRedirect())
    with opener.open(urllib.request.Request(url, headers=headers), timeout=120) as response, temporary.open("wb") as output:
        shutil.copyfileobj(response, output)
    if digest(temporary) != expected.lower():
        temporary.unlink(missing_ok=True)
        raise UpdateError("Downloaded archive SHA-256 mismatch")
    temporary.replace(destination)


def extract_bridge(archive: Path, source: Path) -> None:
    """Extract only known bridge files; reject traversal and duplicate members."""
    found = set()
    with zipfile.ZipFile(archive) as package:
        for member in package.infolist():
            name = member.filename.replace("\\", "/")
            if member.is_dir():
                continue
            if name not in BRIDGE_FILES or name in found or member.file_size > 20_000_000:
                raise UpdateError(f"Unexpected bridge archive member: {name}")
            target = source / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(package.read(member))
            found.add(name)
    if not {"src/bridge_generated.rs", "src/bridge_generated.io.rs", "flutter/lib/generated_bridge.dart", "flutter/lib/generated_bridge.freezed.dart"} <= found:
        raise UpdateError("Incomplete bridge archive")


async def run(arguments: list[str], cwd: Path, log: Path | None = None) -> str:
    """Run checked processes without shell interpolation."""
    process = await asyncio.create_subprocess_exec(*arguments, cwd=cwd,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
    output = bytearray()
    stream = log.open("ab") if log else None
    try:
        while chunk := await process.stdout.read(65536):
            output.extend(chunk)
            if len(output) > 4_000_000:
                del output[:-4_000_000]
            if stream:
                stream.write(chunk)
                stream.flush()
        code = await process.wait()
    finally:
        if stream:
            stream.close()
    text = output.decode("utf-8", errors="replace")
    if code:
        raise UpdateError(f"Command failed ({code}): {arguments[0]}\n{text[-4000:]}")
    return text.strip()


def run_bytes(arguments: list[str], cwd: Path) -> bytes:
    """Capture binary-safe output, e.g. a patch mixing UTF-8 text and base85 hunks."""
    result = subprocess.run(arguments, cwd=cwd, capture_output=True)
    if result.returncode:
        raise UpdateError(f"Command failed ({result.returncode}): {' '.join(arguments[:3])}\n"
                          + result.stderr.decode("utf-8", errors="replace")[-2000:])
    return result.stdout


def postconditions(source: Path) -> None:
    """Check the requested tray-only contract before compiling."""
    page = (source / "flutter/lib/desktop/pages/server_page.dart").read_text(encoding="utf-8-sig")
    main = (source / "flutter/lib/main.dart").read_text(encoding="utf-8-sig")
    model = (source / "flutter/lib/models/server_model.dart").read_text(encoding="utf-8-sig")
    if "_ActiveSessionIndicator" in page or "compactWindowsSession" in page + main + model:
        raise UpdateError("The compact session indicator was reintroduced")
    if "!_hideCm || _connectionsRequested" not in model or "!model.shouldShowCm" not in main:
        raise UpdateError("Tray-only CM visibility invariant is missing")
    if "requestConnectionManager" not in model or "syntrix-cm-show-active" not in (source / "src/tray.rs").read_text():
        raise UpdateError("Tray opening path is missing")
    if not (source / HIDE_CM_TEST).is_file():
        raise UpdateError("The hide_cm regression test is missing")
    settings = (source / "flutter/lib/desktop/pages/desktop_setting_page.dart").read_text(encoding="utf-8-sig")
    for name, text in (("About page", settings),
                       ("runner version info", (source / "flutter/windows/runner/Runner.rc").read_text(encoding="utf-8-sig")),
                       ("portable version info", (source / "libs/portable/Cargo.toml").read_text(encoding="utf-8-sig"))):
        if ATTRIBUTION not in text:
            raise UpdateError(f"The SYNTRIX attribution to {ATTRIBUTION} is missing from the {name}")
    common = (source / "src/common.rs").read_text(encoding="utf-8-sig")
    if "SYNTRIX_HIDDEN_ACTION_OPTIONS" not in common or "_syntrixHiddenActions" not in settings             or any(f'"{key}"' not in common for key in HIDDEN_ACTION_OPTIONS):
        raise UpdateError("The SYNTRIX hidden-by-default toolbar and menu options are missing")
    for path in (source / "src").rglob("*.rs"):
        for number, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            if "is_pro(" in line and not line.lstrip().startswith("//"):
                raise UpdateError(f"is_pro() is used again in {path.relative_to(source).as_posix()}:{number}")


def cm_show_sites(source: Path) -> dict[str, int]:
    """Fingerprint every code path able to show the CM window, so new upstream ones are noticed."""
    sites: dict[str, int] = {}

    def count(relative: str, pattern: str, text: str) -> None:
        if found := text.count(pattern):
            sites[f"{relative}::{pattern}"] = found

    for path in sorted((source / "flutter/lib").rglob("*.dart")):
        relative = path.relative_to(source).as_posix()
        text = path.read_text(encoding="utf-8-sig", errors="replace")
        count(relative, "showCmWindow(", text)
        if relative in CM_WINDOW_FILES:
            for pattern in ("windowOnTop(", "windowManager.show("):
                count(relative, pattern, text)
    for path in sorted((source / "src").rglob("*.rs")):
        count(path.relative_to(source).as_posix(), '"--cm"', path.read_text(encoding="utf-8", errors="replace"))
    return sites


def describe_site_changes(expected: dict[str, int], actual: dict[str, int]) -> str:
    """List the differences a maintainer must review before accepting them."""
    return "\n".join(f"  {key}: {expected.get(key, 0)} -> {actual.get(key, 0)}"
                     for key in sorted(set(expected) | set(actual)) if expected.get(key, 0) != actual.get(key, 0))


def _significant(lines: list[str]) -> list[str]:
    """Lines that carry code: whitespace, blank lines and // comment lines are ignored."""
    return [line.strip() for line in lines if line.strip() and not line.strip().startswith("//")]


def resolve_trivial_conflicts(path: Path) -> bool:
    """Resolve diff3 conflicts where one side changed only comments or whitespace; True when none remain.

    Taking the other side's change is then lossless for code. Any other conflict is left for review."""
    lines = path.read_bytes().decode("utf-8").splitlines(keepends=True)
    output, index, unresolved = [], 0, False
    while index < len(lines):
        if not lines[index].startswith("<<<<<<< "):
            output.append(lines[index])
            index += 1
            continue
        start, current, has_base = index, "ours", False
        sections = {"ours": [], "base": [], "theirs": []}
        index += 1
        while index < len(lines) and not lines[index].startswith(">>>>>>> "):
            if lines[index].startswith("||||||| "):
                current, has_base = "base", True
            elif lines[index].rstrip() == "=======":
                current = "theirs"
            else:
                sections[current].append(lines[index])
            index += 1
        block = lines[start:index + 1]
        index += 1
        ours, base, theirs = (_significant(sections[key]) for key in ("ours", "base", "theirs"))
        if has_base and ours == base:       # upstream changed only comments here: keep the patch's change
            output.extend(sections["theirs"])
        elif has_base and (theirs == base or ours == theirs):  # the patch changed only comments: keep upstream
            output.extend(sections["ours"])
        else:
            output.extend(block)
            unresolved = True
    path.write_bytes("".join(output).encode("utf-8"))
    return not unresolved


async def prepare_source(git: str, source: Path, selection: dict, profile_root: Path, profile: dict, log: Path) -> None:
    """Prepare an isolated checkout and apply the patch with conflict detection."""
    source.mkdir(parents=True, exist_ok=False)
    for args in (["init", str(source)], ["-C", str(source), "remote", "add", "origin", "https://github.com/rustdesk/rustdesk.git"],
                 ["-C", str(source), "config", "core.longpaths", "true"],
                 ["-C", str(source), "fetch", "--depth=1", "origin", selection["commit"]],
                 ["-C", str(source), "checkout", "--detach", selection["commit"]]):
        await run([git] + args, source.parent, log)
    if selection["commit"] != profile["baseCommit"]:
        await run([git, "fetch", "--depth=1", "origin", profile["baseCommit"]], source, log)
    patch = profile_root / profile["patch"]
    if digest(patch) != profile["patchSha256"]:
        raise UpdateError("Customization patch integrity check failed")
    branding = profile.get("branding", {})
    try:
        await run([git, "-c", "merge.conflictStyle=diff3", "apply", "--3way", "--index"] + [f"--exclude={name}" for name in branding] + [str(patch)], source, log)
    except UpdateError as error:
        conflicts = (await run([git, "diff", "--name-only", "--diff-filter=U"], source, log)).strip()
        if not conflicts:
            raise UpdateError(f"The patch does not apply to {selection['tag']}; checkout left in {source}.\n{error}") from error
    conflicts = await run([git, "diff", "--name-only", "--diff-filter=U"], source, log)
    for name in conflicts.split():
        if resolve_trivial_conflicts(source / name):
            await run([git, "add", "--", name], source, log)
            print(f"Resolved a comment-only conflict automatically: {name}", flush=True)
    conflicts = await run([git, "diff", "--name-only", "--diff-filter=U"], source, log)
    if conflicts:
        raise UpdateError("Patch conflicts must be resolved by hand (see maintenance/README.md) in:\n"
                          + conflicts + f"\nCheckout left in {source}")
    for name, expected in branding.items():
        asset = profile_root / "branding" / name
        if digest(asset) != expected:
            raise UpdateError(f"Branding asset integrity check failed: {name}")
        shutil.copyfile(asset, source / name)
    if branding:
        await run([git, "add", "--"] + list(branding), source, log)
    await run([git, "submodule", "update", "--init", "--recursive"], source, log)
    postconditions(source)


async def bridge_artifact(run_ids: list[int]) -> tuple[int | None, dict | None]:
    """Return the first non-expired bridge artifact that carries a SHA-256 digest."""
    for run_id in run_ids:
        artifacts = await api(f"actions/runs/{run_id}/artifacts?per_page=100")
        selected = next((a for a in artifacts["artifacts"] if a["name"] == "bridge-artifact" and not a["expired"]
                         and a.get("digest", "").startswith("sha256:")), None)
        if selected:
            return run_id, selected
    return None, None


async def find_bridge(selection: dict) -> dict:
    """Prefer CI output of the exact commit; otherwise a later run whose codegen inputs are identical."""
    commit = selection["commit"]
    if selection.get("runId"):
        run_ids = [selection["runId"]]
    else:
        runs = await api("actions/runs?head_sha=" + commit + "&per_page=100")
        run_ids = [r["id"] for r in runs["workflow_runs"] if r["head_sha"] == commit
                   and r.get("head_repository", {}).get("full_name") == "rustdesk/rustdesk"]
    run_id, artifact = await bridge_artifact(run_ids)
    if artifact:
        return {"runId": run_id, "commit": commit, "artifact": artifact, "match": "exact"}
    details = await api("commits/" + commit)
    since = details["commit"]["committer"]["date"][:10]
    runs = []
    for page in range(1, 4):
        batch = (await api(f"actions/runs?branch=master&created=%3E%3D{since}&per_page=100&page={page}"))["workflow_runs"]
        runs.extend(r for r in batch if r["status"] == "completed" and r["head_sha"] != commit
                    and r.get("head_repository", {}).get("full_name") == "rustdesk/rustdesk")
        if len(batch) < 100:
            break
    first_seen: dict[str, str] = {}
    for item in runs:
        first_seen[item["head_sha"]] = min(first_seen.get(item["head_sha"], item["created_at"]), item["created_at"])
    for head, _ in sorted(first_seen.items(), key=lambda item: item[1])[:BRIDGE_SEARCH_LIMIT]:
        comparison = await api(f"compare/{commit}...{head}")
        files = {f["filename"] for f in comparison.get("files", [])}
        if comparison.get("status") != "ahead" or len(comparison.get("files", [])) >= 250 or files & BRIDGE_INPUTS:
            continue
        run_id, artifact = await bridge_artifact([r["id"] for r in runs if r["head_sha"] == head])
        if artifact:
            print(f"Bridge: reusing run {run_id} on {head[:12]}, {comparison['ahead_by']} commits after "
                  f"{commit[:12]}, with unchanged codegen inputs.", flush=True)
            return {"runId": run_id, "commit": head, "artifact": artifact, "match": "compatible",
                    "aheadBy": comparison["ahead_by"]}
    raise UpdateError("No SHA-256-verified bridge artifact for this commit, nor for a later commit with identical "
                      f"codegen inputs ({', '.join(sorted(BRIDGE_INPUTS))}). Retry after the next upstream CI run.")


async def download_bridge(found: dict, cache: Path) -> Path:
    """Download a CI bridge archive and check it against GitHub's recorded digest."""
    artifact = found["artifact"]
    archive = cache / "downloads" / (str(artifact["id"]) + "-bridge.zip")
    url = artifact["archive_download_url"] if github_token() else \
        f"https://nightly.link/rustdesk/rustdesk/actions/runs/{found['runId']}/bridge-artifact.zip"
    await asyncio.to_thread(download_sync, url, archive, artifact["digest"].split(":", 1)[1], bool(github_token()))
    return archive


def check_bridge_coverage(source: Path) -> int:
    """Every public FFI function must have a generated wire entry point."""
    names = set(re.findall(r"(?m)^pub (?:async )?fn (\w+)", (source / "src/flutter_ffi.rs").read_text(encoding="utf-8")))
    generated = (source / "src/bridge_generated.rs").read_text(encoding="utf-8") + \
        (source / "src/bridge_generated.io.rs").read_text(encoding="utf-8")
    missing = sorted(name for name in names if f"wire_{name}" not in generated)
    if not names or missing:
        raise UpdateError("Bridge does not match src/flutter_ffi.rs; missing: " + ", ".join(missing[:20]))
    return len(names)


async def restore_bridge(selection: dict, source: Path, profile_root: Path, profile: dict, cache: Path) -> None:
    """Use matching CI output instead of running bridge codegen in the source tree."""
    if selection["commit"] == profile["baseCommit"]:
        archive = profile_root / profile["bridgeArchive"]
        if digest(archive) != profile["bridgeArchiveSha256"]:
            raise UpdateError("Baseline bridge integrity check failed")
    else:
        archive = await download_bridge(await find_bridge(selection), cache)
    await asyncio.to_thread(extract_bridge, archive, source)
    print(f"Bridge covers all {check_bridge_coverage(source)} FFI functions.", flush=True)


async def rebase_profile(git: str, source: Path, selection: dict, profile_root: Path, profile: dict,
                         sites: dict[str, int], cache: Path) -> dict:
    """Make the prepared checkout the new baseline: patch, bridge and metadata."""
    found = await find_bridge(selection)
    archive = await download_bridge(found, cache)
    await asyncio.to_thread(extract_bridge, archive, source)
    check_bridge_coverage(source)
    packer = source / "libs/portable/Cargo.toml"
    if packer.exists():
        # The portable EXE metadata names the version; keep it in step with the new baseline.
        text = packer.read_bytes().decode("utf-8")
        renamed = re.sub(r'(?m)^OriginalFilename\s*=\s*"SYNTRIX-[^"]+"',
                         f'OriginalFilename = "SYNTRIX-{cargo_version(source)}-x64-portable.exe"', text)
        if renamed != text:
            packer.write_bytes(renamed.encode("utf-8"))
            await run([git, "add", "--", "libs/portable/Cargo.toml"], source)
    excludes = [f":(exclude){name}" for name in profile.get("branding", {})]
    patch = run_bytes([git, "diff", "--cached", "--binary", "--full-index", "--", "."] + excludes, source)
    changed = run_bytes([git, "diff", "--cached", "--name-only"], source).decode("utf-8").split()
    if not patch.strip():
        raise UpdateError("The rebased patch is empty")
    (profile_root / profile["patch"]).write_bytes(patch)
    shutil.copyfile(archive, profile_root / profile["bridgeArchive"])
    updated = {**profile,
               "previousBase": {"tag": profile.get("baseTag"), "commit": profile["baseCommit"]},
               "baseTag": selection["tag"], "basePublished": selection.get("published"),
               "baseCommit": selection["commit"],
               "patchSha256": digest(profile_root / profile["patch"]),
               "bridgeArchiveSha256": digest(profile_root / profile["bridgeArchive"]),
               "bridgeSource": {"runId": found["runId"], "commit": found["commit"], "match": found["match"],
                                "artifactId": found["artifact"]["id"]},
               "patchedFiles": changed, "cmShowSites": sites}
    write_json(profile_root / "profile.json", updated)
    manifest = profile_root.parent / "source-manifest.json"
    if manifest.exists():
        write_json(manifest, {**read_json(manifest), "baseCommit": updated["baseCommit"],
                              "patchSha256": updated["patchSha256"]})
    print(f"Rebased the {profile['variant']} profile on {selection['tag']} ({selection['commit'][:12]}).", flush=True)
    return updated


def is_junction(path: Path) -> bool:
    """True for a Windows directory junction (Path.is_junction needs Python 3.12)."""
    try:
        return getattr(os.lstat(path), "st_reparse_tag", 0) == stat.IO_REPARSE_TAG_MOUNT_POINT
    except OSError:
        return False


def remove_tree(path: Path) -> None:
    """Delete a directory, including read-only files left by Git; never descend into the build-cache link."""
    link = path / "target"
    if is_junction(link):
        os.rmdir(link)
    if os.name == "nt":
        # A built checkout holds directory symlinks into the shared pub cache (Flutter .plugin_symlinks);
        # rmdir /s removes links without following them, where shutil.rmtree cannot delete them.
        subprocess.run(["cmd", "/d", "/c", "rmdir", "/s", "/q", str(path)], capture_output=True, check=False)
        if not path.exists():
            return
    def retry(function, target, *_):
        os.chmod(target, stat.S_IWRITE)
        function(target)
    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=retry)
    else:
        shutil.rmtree(path, onerror=retry)


def cargo_version(root: Path) -> str:
    """Read the package version a source tree declares."""
    with (root / "Cargo.toml").open("rb") as stream:
        return tomllib.load(stream)["package"]["version"]


def baseline_document(profile: dict, selection: dict, hbb_common: str, functions: int,
                      old_version: str, new_version: str) -> str:
    """Describe where the snapshot comes from, from verified facts only."""
    previous = profile.get("previousBase") or {}
    bridge = profile.get("bridgeSource") or {}
    if bridge.get("match") == "exact":
        origin = f"the `bridge-artifact` of upstream CI run {bridge.get('runId')} on the release commit"
    else:
        inputs = ", ".join(f"`{name}`" for name in sorted(BRIDGE_INPUTS))
        origin = (f"the `bridge-artifact` of upstream CI run {bridge.get('runId')} on commit "
                  f"`{str(bridge.get('commit'))[:12]}`, a later commit in which {inputs} are identical")
    previous_label = f" `{previous['tag']}`" if previous.get("tag") else ""
    return f"""# SYNTRIX upstream baseline

Generated by `maintenance/update_syntrix.py` on {datetime.now(timezone.utc):%Y-%m-%d} from https://github.com/rustdesk/rustdesk.

| Reference | Commit |
| --- | --- |
| Release `{selection['tag']}` (published {str(selection.get('published', ''))[:10]}), version {new_version} | `{selection['commit']}` |
| Previous SYNTRIX baseline{previous_label}, version {old_version} | `{previous.get('commit', 'unknown')}` |
| `libs/hbb_common` at this baseline | `{hbb_common}` |

The SYNTRIX patch was rebased automatically with a three-way merge and no conflicts. Branded icons are
copied from `maintenance/branding/` rather than stored as binary diffs.

The bridge comes from {origin}. Its SHA-256 matches the digest recorded by GitHub, and every public
function of `src/flutter_ffi.rs` ({functions}) has a matching `wire_` entry point.

The code paths able to show the connection manager window are recorded in `maintenance/profile.json`
(`cmShowSites`); an update stops when upstream adds or removes one, until a maintainer reviews it.
"""


async def refresh_snapshot(git: str, source: Path, repository: Path, profile: dict, selection: dict) -> None:
    """Replace the repository's source snapshot with the rebased tree, keeping SYNTRIX documents."""
    target = repository / "source"
    staging = repository / f".source-staging-{uuid.uuid4().hex[:8]}"
    old_version = cargo_version(target) if (target / "Cargo.toml").exists() else "unknown"
    await run([git, "checkout-index", "-a", "-f", f"--prefix={staging.as_posix()}/"], source)
    hbb = source / "libs/hbb_common"
    if (hbb / ".git").exists():
        await run([git, "-C", str(hbb), "checkout-index", "-a", "-f",
                   f"--prefix={(staging / 'libs/hbb_common').as_posix()}/"], source)
    new_version = cargo_version(staging)
    for name in profile.get("snapshotExtras", []):
        if name.endswith("BASELINE.md") or not (target / name).exists():
            continue
        destination = staging / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        if name.endswith(".md") and old_version != "unknown":
            text = (target / name).read_text(encoding="utf-8").replace(old_version, new_version)
            destination.write_text(text, encoding="utf-8")
        else:
            shutil.copyfile(target / name, destination)
    hbb_commit = await run([git, "rev-parse", "HEAD:libs/hbb_common"], source)
    document = staging / "docs/BASELINE.md"
    document.parent.mkdir(parents=True, exist_ok=True)
    document.write_text(baseline_document(profile, selection, hbb_commit, check_bridge_coverage(source),
                                          old_version, new_version), encoding="utf-8")
    if target.exists():
        remove_tree(target)
    staging.rename(target)
    print(f"Source snapshot refreshed: {target}", flush=True)


def stage_release(profile_root: Path, output: Path, state: Path) -> Path:
    """Copy a verified package into the repository's release folder and point latest.json at it."""
    release = profile_root.parent / "release"
    if not release.is_dir():
        raise UpdateError(f"No release folder to stage into: {release}")
    report = read_json(state)
    artifact = output / report["artifact"]
    if digest(artifact) != report["sha256"]:
        raise UpdateError("Verified artifact changed before staging")
    target = next((folder for folder in sorted(release.iterdir()) if (folder / artifact.name).is_file()
                   and digest(folder / artifact.name) == report["sha256"]), None)
    if target is None:
        stamp = "tray-only-" + datetime.now(timezone.utc).strftime("%Y%m%d")
        target, suffix = release / stamp, 2
        while target.exists():
            target, suffix = release / f"{stamp}-{suffix}", suffix + 1
        target.mkdir()
        archive = artifact.with_suffix(".zip")
        for name in (artifact, archive, artifact.with_name(artifact.name + ".sha3-256"),
                     archive.with_name(archive.name + ".sha3-256"), output / "build-verification.json"):
            shutil.copyfile(name, target / name.name)
    sha3 = (target / (artifact.name + ".sha3-256")).read_text(encoding="ascii").split()[0]
    write_json(release / "latest.json", {"variant": report["variant"], "version": report["version"],
                                         "sha256": report["sha256"], "sha3_256": sha3,
                                         "artifact": f"{target.name}/{artifact.name}"})
    print(f"Staged {report['version']} in {target}", flush=True)
    return target


def profiles(variant: str) -> list[tuple[Path, dict]]:
    """Support both the complete workspace and self-contained distributions."""
    locations = [ROOT] if (ROOT / "profile.json").exists() else [ROOT / "GoLive-Public/maintenance", ROOT / "Repository-Private/maintenance"]
    result = [(p, read_json(p / "profile.json")) for p in locations if (p / "profile.json").exists()]
    result = [(p, data) for p, data in result if variant == "both" or data["variant"] == variant]
    if not result:
        raise UpdateError("No matching customization profile")
    return result


def verified_state(output: Path) -> Path | None:
    """Return the report of an existing, unchanged verified build."""
    state = output / "update-result.json"
    if not state.exists():
        return None
    previous = read_json(state)
    artifact = output / previous["artifact"]
    return state if artifact.exists() and digest(artifact) == previous["sha256"] else None


async def main_async(args: argparse.Namespace) -> None:
    """Resolve, prepare, verify, and optionally compile every selected variant."""
    selection = await resolve_release(args.channel, args.tag)
    print(json.dumps(selection, indent=2), flush=True)
    if args.plan:
        return
    if args.rebase and args.stage_release and not args.force and all(
            profile["baseCommit"] == selection["commit"] for _, profile in profiles(args.variant)):
        print(f"Already up to date: SYNTRIX is based on RustDesk {selection['tag']}, the newest release. "
              "Nothing to build (use -Force to rebuild).", flush=True)
        return
    helper = ROOT / "Build-Syntrix.ps1"
    if not helper.exists():
        helper = ROOT / "maintenance/Build-Syntrix.ps1"
    powershell = shutil.which("pwsh") or shutil.which("powershell")
    if not powershell:
        raise UpdateError("Windows PowerShell or PowerShell 7 is required")
    git = shutil.which("git")
    if not git:
        await run([powershell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(helper.parent / "Prepare-Toolchain.ps1"), "-ToolchainRoot", str(args.toolchain), "-GitOnly"], ROOT)
        git = str(args.toolchain / "git/cmd/git.exe")
    label = re.sub(r"[^A-Za-z0-9._-]", "_", selection["tag"])
    for profile_root, profile in profiles(args.variant):
        rebase = args.rebase and selection["commit"] != profile["baseCommit"]
        if not rebase and not args.force:
            output = args.output / profile["variant"] / f"{label}-{selection['commit'][:12]}-{profile['patchSha256'][:12]}"
            if state := verified_state(output):
                print(f"Already built and verified: {output / read_json(state)['artifact']}", flush=True)
                if args.stage_release:
                    stage_release(profile_root, output, state)
                continue
        work = args.cache / "work" / (profile["variant"] + "-" + selection["commit"][:12] + "-" + uuid.uuid4().hex[:8])
        log = args.cache / "logs" / (work.name + ".log")
        log.parent.mkdir(parents=True, exist_ok=True)
        try:
            print(f"Preparing {profile['variant']}: {work}", flush=True)
            await prepare_source(git, work, selection, profile_root, profile, log)
            sites = cm_show_sites(work)
            expected = profile.get("cmShowSites")
            if expected is not None and sites != expected and not (rebase and args.accept_cm_sites):
                raise UpdateError("Code paths able to show the connection manager changed upstream:\n"
                                  + describe_site_changes(expected, sites)
                                  + f"\nReview them in {work} (each must respect shouldShowCm / --hide), "
                                  "then rerun with -AcceptCmSites (--accept-cm-sites).")
            if rebase:
                profile = await rebase_profile(git, work, selection, profile_root, profile, sites, args.cache)
            write_json(work / "syntrix-source.json", {**selection, "variant": profile["variant"], "patchSha256": profile["patchSha256"]})
            if args.prepare_only:
                print(f"Patch and visibility checks passed: {work}", flush=True)
                continue
            await restore_bridge(selection, work, profile_root, profile, args.cache)
            output = args.output / profile["variant"] / f"{label}-{selection['commit'][:12]}-{profile['patchSha256'][:12]}"
            await run([powershell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(helper),
                       "-Source", str(work), "-ToolchainRoot", str(args.toolchain), "-Output", str(output), "-Variant", profile["variant"], "-Python", sys.executable]
                      + ([] if args.no_build_cache else ["-CargoCache", str(args.cache / "cargo-target" / profile["variant"])]), ROOT, log)
            report = read_json(output / "build-verification.json")
            artifact = output / report["artifact"]
            if digest(artifact) != report["sha256"]:
                raise UpdateError("Published artifact changed after build verification")
            state = output / "update-result.json"
            write_json(state, {**selection, **report, "patchSha256": profile["patchSha256"]})
            print(f"Verified output: {artifact}", flush=True)
            if args.stage_release:
                if rebase and (profile_root.parent / "source").is_dir():
                    await refresh_snapshot(git, work, profile_root.parent, profile, selection)
                stage_release(profile_root, output, state)
            # The verified package and the build cache hold everything worth keeping; failed checkouts stay for review.
            remove_tree(work)
        except Exception as error:
            write_json(log.with_suffix(".failure.json"), {**selection, "variant": profile["variant"], "error": str(error), "log": str(log)})
            raise


def main() -> None:
    """Parse unattended update options; never install or restart services."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--channel", choices=["auto", "stable", "nightly"], default="auto")
    parser.add_argument("--tag", help="Select an explicit published tag instead of automatic discovery")
    parser.add_argument("--variant", choices=["public", "private", "both"], default="both")
    parser.add_argument("--cache", type=Path, default=default_cache())
    parser.add_argument("--toolchain", type=Path, default=Path.home() / ".syntrix-toolchain")
    parser.add_argument("--output", type=Path, default=default_cache() / "releases")
    parser.add_argument("--plan", action="store_true", help="Resolve current release and exact source SHA only")
    parser.add_argument("--prepare-only", action="store_true", help="Download source, apply patch, and check tray-only invariants")
    parser.add_argument("--force", action="store_true", help="Build again even if verified output already exists")
    parser.add_argument("--rebase", action="store_true",
                        help="Make the selected release the new baseline: rebase the patch, fetch its bridge, update the profile")
    parser.add_argument("--accept-cm-sites", action="store_true",
                        help="With --rebase, accept reviewed changes to the code paths that can show the CM")
    parser.add_argument("--no-build-cache", action="store_true",
                        help="Compile from scratch instead of reusing the persistent Cargo build cache")
    parser.add_argument("--stage-release", action="store_true",
                        help="Copy the verified package into release/, update latest.json and the source snapshot")
    args = parser.parse_args()
    if args.accept_cm_sites and not args.rebase:
        parser.error("--accept-cm-sites requires --rebase")
    for key in ["cache", "toolchain", "output"]:
        setattr(args, key, getattr(args, key).resolve())
    try:
        asyncio.run(main_async(args))
    except (UpdateError, OSError, ValueError) as error:
        print(f"Update stopped: {error}", file=sys.stderr)
        raise SystemExit(1) from error


if __name__ == "__main__":
    main()
