#!/usr/bin/env python3
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

TLA2TOOLS_VERSION = "1.7.4"
TLA2TOOLS_SHA256 = "936a262061c914694dfd669a543be24573c45d5aa0ff20a8b96b23d01e050e88"
TLA2TOOLS_URL = (
    "https://github.com/tlaplus/tlaplus/releases/download/v1.7.4/tla2tools.jar"
)
SKILL_DIR = Path(__file__).resolve().parent


def jar_path():
    configured = os.environ.get("TLA2TOOLS")
    if configured:
        path = Path(configured)
        if not path.is_file():
            raise SystemExit("error: TLA2TOOLS does not name a file: %s" % configured)
        if hashlib.sha256(path.read_bytes()).hexdigest() != TLA2TOOLS_SHA256:
            raise SystemExit(
                "error: TLA2TOOLS is not tla2tools.jar %s" % TLA2TOOLS_VERSION
            )
        return path

    cache = (
        Path.home()
        / ".cache"
        / "lg-e8-formal"
        / ("tla2tools-%s.jar" % TLA2TOOLS_VERSION)
    )
    if cache.is_file():
        if hashlib.sha256(cache.read_bytes()).hexdigest() != TLA2TOOLS_SHA256:
            raise SystemExit("error: cached tla2tools checksum mismatch: %s" % cache)
        return cache

    cache.parent.mkdir(parents=True, exist_ok=True)
    print("Downloading tla2tools %s ..." % TLA2TOOLS_VERSION, file=sys.stderr)
    request = urllib.request.Request(
        TLA2TOOLS_URL, headers={"User-Agent": "lg-e8-formal-check"}
    )
    with urllib.request.urlopen(request, timeout=120) as response:
        data = response.read()
    if hashlib.sha256(data).hexdigest() != TLA2TOOLS_SHA256:
        raise SystemExit("error: downloaded tla2tools checksum mismatch")
    temporary = cache.with_suffix(".tmp")
    temporary.write_bytes(data)
    temporary.replace(cache)
    return cache


def main():
    java = os.environ.get("JAVA") or shutil.which("java")
    if not java:
        raise SystemExit("error: Java 11 or later is required; set JAVA or add java to PATH")
    jar = jar_path()
    with tempfile.TemporaryDirectory(prefix="lg-e8-tlc-") as metadir:
        argv = [
            java,
            "-XX:+UseParallelGC",
            "-cp",
            str(jar),
            "tlc2.TLC",
            "-workers",
            "1",
            "-metadir",
            metadir,
            "-config",
            str(SKILL_DIR / "BootHook.cfg"),
            str(SKILL_DIR / "BootHook.tla"),
        ]
        return subprocess.run(argv, cwd=str(SKILL_DIR)).returncode


if __name__ == "__main__":
    sys.exit(main())
