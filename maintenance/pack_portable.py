"""Run RustDesk's libs/portable/generate.py with faster, byte-identical Brotli compression.

generate.py compresses every bundle file with brotli.compress(content, quality=level) one after another. Brotli is
deterministic, so the same bytes and quality always give the same output: compress all files in parallel first, keep
results on disk for files that did not change since the last build, and answer generate.py's calls from that table.

Usage: python pack_portable.py <path to generate.py> <generate.py arguments...>
Optional: SYNTRIX_BROTLI_CACHE=<directory> keeps compressed files between builds (entries unused for 60 days expire).
"""
from __future__ import annotations

import concurrent.futures
import hashlib
import os
from pathlib import Path
import runpy
import sys
import time

import brotli

EXPIRY_SECONDS = 60 * 24 * 3600


def option(arguments: list[str], short: str, long: str, default: str | None) -> str | None:
    for index, argument in enumerate(arguments):
        if argument in (short, long) and index + 1 < len(arguments):
            return arguments[index + 1]
        if argument.startswith(long + "="):
            return argument.split("=", 1)[1]
    return default


def key(content: bytes, quality: int) -> str:
    return hashlib.sha256(b"%d:" % quality + content).hexdigest()


def compress_file(path: str, quality: int) -> tuple[str, bytes]:
    content = Path(path).read_bytes()
    return key(content, quality), brotli.compress(content, quality=quality)


def main() -> None:
    script, arguments = sys.argv[1], sys.argv[2:]
    folder = option(arguments, "-f", "--folder", "./rustdesk")
    quality = int(option(arguments, "-l", "--level", "11"))
    cache = Path(os.environ["SYNTRIX_BROTLI_CACHE"]) if os.environ.get("SYNTRIX_BROTLI_CACHE") else None
    table: dict[str, bytes] = {}
    pending: list[str] = []
    started = time.monotonic()
    for path in sorted(Path(folder).rglob("*")):
        if not path.is_file():
            continue
        entry = cache / key(path.read_bytes(), quality) if cache else None
        if entry and entry.is_file():
            table[entry.name] = entry.read_bytes()
            os.utime(entry)
        else:
            pending.append(str(path))
    # Largest files first, so the longest compressions start immediately.
    pending.sort(key=lambda name: os.path.getsize(name), reverse=True)
    with concurrent.futures.ProcessPoolExecutor(max_workers=os.cpu_count() or 1) as pool:
        for name, data in pool.map(compress_file, pending, [quality] * len(pending)):
            table[name] = data
            if cache:
                cache.mkdir(parents=True, exist_ok=True)
                temporary = cache / (name + ".tmp")
                temporary.write_bytes(data)
                os.replace(temporary, cache / name)
    if cache and cache.is_dir():
        for entry in cache.iterdir():
            if time.time() - entry.stat().st_mtime > EXPIRY_SECONDS:
                entry.unlink(missing_ok=True)
    print(f"Brotli: {len(pending)} files compressed, {len(table) - len(pending)} reused, "
          f"{time.monotonic() - started:.0f} s", flush=True)

    original = brotli.compress

    def compress(content, quality: int = 11, **options):
        found = table.get(key(bytes(content), quality)) if not options else None
        return found if found is not None else original(content, quality=quality, **options)

    brotli.compress = compress
    sys.argv = [script] + arguments
    sys.path.insert(0, str(Path(script).resolve().parent))
    runpy.run_path(script, run_name="__main__")


if __name__ == "__main__":
    main()
