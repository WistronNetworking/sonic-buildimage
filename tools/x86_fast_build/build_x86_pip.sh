#!/usr/bin/env bash
set -euo pipefail

DEST="/opt/sonic-x86-pip"
STAGE="/opt/sonic-x86-pip.new"
BIN_DIR="/opt/sonic-x86-bin/bin"

sudo rm -rf "$STAGE"
sudo mkdir -p "$STAGE/lib" "$STAGE/usr/lib" "$STAGE/usr/local/bin" "$STAGE/usr/local/lib" "$STAGE/etc/ssl/certs" "$BIN_DIR"

# CRITICAL: Never run patchelf on ld-musl-x86_64.so.1 or any musl ELF inside /opt/sonic-x86-pip!
docker run --rm --platform linux/amd64 -v "$STAGE:/dest" python:3.13-alpine sh -eux -c '
  pip install --no-cache-dir installer packaging
  cp -a /lib/*.so* /dest/lib/
  cp -a /usr/lib/*.so* /dest/usr/lib/
  cp -a /usr/local/bin/python3* /dest/usr/local/bin/
  cp -a /usr/local/lib/libpython3* /dest/usr/local/lib/ 2>/dev/null || true
  cp -a /usr/local/lib/python3.13 /dest/usr/local/lib/
  cp -a /etc/ssl/certs/ca-certificates.crt /dest/etc/ssl/certs/
'

sudo tee "$STAGE/sonic_host_pip.py" > /dev/null << 'HOST_PIP_PY_EOF'
#!/usr/bin/env python3
"""Native x86_64 host-side Python 3.13 wheel installer for target arm64 SONiC fsroot."""

from __future__ import annotations

import argparse
import csv
import hashlib
import importlib.metadata as im
import json
import os
import shutil
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from installer import install
from installer.destinations import SchemeDictionaryDestination
from installer.sources import WheelFile
from packaging.requirements import Requirement
from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.tags import Tag, compatible_tags, cpython_tags
from packaging.utils import canonicalize_name, parse_wheel_filename
from packaging.version import InvalidVersion, Version

FALLBACK_EXIT = 42
TARGET_PY_VER = "3.13.5"
TARGET_ENV = {
    "os_name": "posix",
    "sys_platform": "linux",
    "platform_machine": "aarch64",
    "platform_python_implementation": "CPython",
    "platform_release": "6.12.41",
    "platform_system": "Linux",
    "platform_version": "#1 SMP PREEMPT",
    "python_version": "3.13",
    "python_full_version": TARGET_PY_VER,
    "implementation_name": "cpython",
    "implementation_version": TARGET_PY_VER,
}

ARM64_PLATFORMS = (
    [f"manylinux_2_{v}_aarch64" for v in range(41, 16, -1)]
    + ["manylinux2014_aarch64", "linux_aarch64", "any"]
)
SUPPORTED_TAGS = list(
    cpython_tags((3, 13), abis=["cp313", "abi3", "none"], platforms=ARM64_PLATFORMS)
) + list(
    compatible_tags((3, 13), interpreter="cp313", platforms=ARM64_PLATFORMS)
)
TAG_RANK: dict[Tag, int] = {t: i for i, t in enumerate(SUPPORTED_TAGS)}


def log(msg: str) -> None:
    print(f"[sonic-host-pip] {msg}", flush=True)


def scan_dists(site_dir: Path) -> dict[str, tuple[Version, Path]]:
    """Return {canonical_name: (version, metadata_dir_path)}."""
    dists: dict[str, tuple[Version, Path]] = {}
    if not site_dir.is_dir():
        return dists
    for d in im.distributions(path=[str(site_dir)]):
        name = d.metadata.get("Name")
        ver_str = d.metadata.get("Version")
        if not name or not ver_str:
            continue
        try:
            ver = Version(ver_str)
        except InvalidVersion:
            continue
        canon = canonicalize_name(name)
        dist_path = Path(str(d._path))  # type: ignore[attr-defined]
        prev = dists.get(canon)
        if prev is None or ver > prev[0]:
            dists[canon] = (ver, dist_path)
    return dists


def uninstall_dist(dist_path: Path, purelib: Path) -> None:
    """Remove all files listed in RECORD (if present) and remove the info dir."""
    record_file = dist_path / "RECORD"
    if record_file.is_file():
        with record_file.open("r", encoding="utf-8", errors="replace") as f:
            reader = csv.reader(f)
            for row in reader:
                if not row or not row[0]:
                    continue
                rel = row[0]
                if rel.startswith("/") or ".." in Path(rel).parts[:1]:
                    # ../ entries like ../../../bin/foo resolve relative to purelib
                    pass
                target = (purelib / rel).resolve()
                # Safety check: must live inside fsroot/usr/local
                usr_local = purelib.parent.parent.parent.resolve()
                try:
                    target.relative_to(usr_local)
                except ValueError:
                    continue
                if target.is_file() or target.is_symlink():
                    try:
                        target.unlink()
                    except OSError:
                        pass
    if dist_path.exists():
        shutil.rmtree(dist_path, ignore_errors=True)


def wheel_match_score(filename: str) -> tuple[str, Version, int] | None:
    """Return (canonical_name, version, best_tag_rank) if wheel matches target arm64 cp313."""
    if not filename.endswith(".whl"):
        return None
    try:
        name, ver, _build, tags = parse_wheel_filename(filename)
    except Exception:
        return None
    ranks = [TAG_RANK[t] for t in tags if t in TAG_RANK]
    if not ranks:
        return None
    return canonicalize_name(name), ver, min(ranks)


def requires_python_ok(req_py: str | None) -> bool:
    if not req_py:
        return True
    try:
        return SpecifierSet(req_py).contains(TARGET_PY_VER, prereleases=True)
    except InvalidSpecifier:
        return True


def find_best_local_wheel(wheelhouse: Path, pkg_canon: str, spec: SpecifierSet) -> Path | None:
    candidates: list[tuple[Version, int, Path]] = []
    if not wheelhouse.is_dir():
        return None
    allow_pre = bool(spec.prereleases)
    for entry in wheelhouse.iterdir():
        if not entry.is_file() or not entry.name.endswith(".whl"):
            continue
        parsed = wheel_match_score(entry.name)
        if not parsed:
            continue
        w_name, w_ver, rank = parsed
        if w_name != pkg_canon:
            continue
        if w_ver.is_prerelease and not allow_pre:
            continue
        if not spec.contains(w_ver, prereleases=allow_pre):
            continue
        candidates.append((w_ver, -rank, entry))
    if not candidates:
        return None
    candidates.sort(key=lambda x: (x[0], x[1]), reverse=True)
    return candidates[0][2]


def download_best_wheel(wheelhouse: Path, pkg_canon: str, spec: SpecifierSet) -> Path | None:
    url = f"https://pypi.org/simple/{pkg_canon}/"
    req = urllib.request.Request(
        url,
        headers={"Accept": "application/vnd.pypi.simple.v1+json", "User-Agent": "sonic-host-pip/1.0"},
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.load(resp)
    except Exception as exc:
        log(f"PyPI lookup failed for {pkg_canon}: {exc}")
        return None

    allow_pre = bool(spec.prereleases)
    candidates: list[tuple[Version, int, dict]] = []
    for f in data.get("files", []):
        if f.get("yanked"):
            continue
        fname = f.get("filename", "")
        parsed = wheel_match_score(fname)
        if not parsed:
            continue
        w_name, w_ver, rank = parsed
        if w_name != pkg_canon:
            continue
        if w_ver.is_prerelease and not allow_pre:
            continue
        if not spec.contains(w_ver, prereleases=allow_pre):
            continue
        if not requires_python_ok(f.get("requires-python")):
            continue
        candidates.append((w_ver, -rank, f))

    if not candidates:
        return None

    candidates.sort(key=lambda x: (x[0], x[1]), reverse=True)
    best_meta = candidates[0][2]
    fname = best_meta["filename"]
    dl_url = best_meta["url"]
    expected_sha256 = (best_meta.get("hashes") or {}).get("sha256")

    wheelhouse.mkdir(parents=True, exist_ok=True)
    dest = wheelhouse / fname
    tmp = wheelhouse / f".{fname}.part.{os.getpid()}"
    log(f"Downloading {fname} -> {wheelhouse}")
    dl_req = urllib.request.Request(dl_url, headers={"User-Agent": "sonic-host-pip/1.0"})
    h = hashlib.sha256()
    with urllib.request.urlopen(dl_req, timeout=60) as resp, tmp.open("wb") as out:
        while True:
            chunk = resp.read(65536)
            if not chunk:
                break
            h.update(chunk)
            out.write(chunk)
    if expected_sha256 and h.hexdigest().lower() != expected_sha256.lower():
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"sha256 mismatch for {fname}")
    os.chmod(tmp, 0o644)
    tmp.replace(dest)
    return dest


def active_deps(metadata_obj: object, requested_extras: set[str]) -> list[Requirement]:
    reqs: list[Requirement] = []
    raw = metadata_obj.get_all("Requires-Dist") or []  # type: ignore[attr-defined]
    extras_to_check = requested_extras if requested_extras else {""}
    for line in raw:
        r = Requirement(line)
        if r.marker is None:
            reqs.append(r)
            continue
        for ext in extras_to_check:
            env = dict(TARGET_ENV)
            env["extra"] = ext
            if r.marker.evaluate(env):
                reqs.append(r)
                break
    return reqs


def install_wheel_to_fsroot(
    whl_path: Path,
    fsroot: Path,
    local_dists: dict[str, tuple[Version, Path]],
    requested_extras: set[str],
) -> tuple[str, Version, list[Requirement]]:
    purelib = fsroot / "usr/local/lib/python3.13/dist-packages"
    bin_dir = fsroot / "usr/local/bin"
    inc_dir = fsroot / "usr/local/include/python3.13"
    data_dir = fsroot / "usr/local"
    purelib.mkdir(parents=True, exist_ok=True)
    bin_dir.mkdir(parents=True, exist_ok=True)

    with WheelFile.open(whl_path) as source:
        meta = im.PathDistribution(Path("/dev/null"))
        # Read METADATA directly from wheel archive
        from email.parser import Parser
        meta_raw = source.read_dist_info("METADATA")
        if isinstance(meta_raw, bytes):
            meta_raw = meta_raw.decode("utf-8", errors="replace")
        meta_msg = Parser().parsestr(meta_raw)
        pkg_name = meta_msg.get("Name") or source.distribution
        ver_str = meta_msg.get("Version") or source.version
        canon = canonicalize_name(pkg_name)
        ver = Version(ver_str)

        if canon in local_dists:
            uninstall_dist(local_dists[canon][1], purelib)
            del local_dists[canon]

        scheme_dict = {
            "purelib": str(purelib),
            "platlib": str(purelib),
            "scripts": str(bin_dir),
            "headers": str(inc_dir / canon),
            "data": str(data_dir),
        }
        dest = SchemeDictionaryDestination(
            scheme_dict,
            interpreter="/usr/bin/python3",
            script_kind="posix",
            bytecode_optimization_levels=(0,),
            overwrite_existing=True,
        )
        install(
            source=source,
            destination=dest,
            additional_metadata={"INSTALLER": b"pip\n"},
        )
        deps = active_deps(meta_msg, requested_extras)

    # Refresh dist path in local_dists
    for p in purelib.glob("*.dist-info"):
        if canonicalize_name(p.name.rsplit("-", 2)[0]) == canon or p.name.lower().startswith(canon.replace("-", "_") + "-"):
            local_dists[canon] = (ver, p)
            break
    else:
        local_dists.update(scan_dists(purelib))

    return canon, ver, deps


def cmd_install(args: list[str], fsroot: Path, wheelhouse: Path) -> int:
    ignore_installed = False
    no_deps = False
    targets: list[str] = []

    i = 0
    while i < len(args):
        a = args[i]
        if a == "--ignore-installed" or a == "-I":
            ignore_installed = True
        elif a == "--no-deps":
            no_deps = True
        elif a in ("-U", "--upgrade"):
            pass
        elif a.startswith("-"):
            log(f"Unsupported pip option {a!r} -> fallback to chroot pip3")
            return FALLBACK_EXIT
        else:
            targets.append(a)
        i += 1

    if not targets:
        return 0

    apt_dir = fsroot / "usr/lib/python3/dist-packages"
    local_dir = fsroot / "usr/local/lib/python3.13/dist-packages"
    apt_dists = scan_dists(apt_dir)
    local_dists = scan_dists(local_dir)

    local_wheels: list[Path] = []
    req_queue: list[Requirement] = []
    top_ignore: set[str] = set()
    merged_specs: dict[str, SpecifierSet] = {}
    merged_extras: dict[str, set[str]] = {}

    for t in targets:
        p = Path(t)
        if t.endswith(".whl") and p.is_file():
            local_wheels.append(p)
        elif p.exists() or "://" in t or t.endswith((".tar.gz", ".tgz", ".zip")):
            log(f"Non-wheel target {t!r} -> fallback to chroot pip3")
            return FALLBACK_EXIT
        else:
            try:
                r = Requirement(t)
            except Exception:
                log(f"Unparsed requirement {t!r} -> fallback to chroot pip3")
                return FALLBACK_EXIT
            if r.url:
                log(f"URL requirement {t!r} -> fallback to chroot pip3")
                return FALLBACK_EXIT
            canon = canonicalize_name(r.name)
            if ignore_installed:
                top_ignore.add(canon)
            merged_specs[canon] = merged_specs.get(canon, SpecifierSet()) & r.specifier
            merged_extras.setdefault(canon, set()).update(r.extras)
            req_queue.append(r)

    # First install any local wheel paths directly
    for whl in local_wheels:
        canon, ver, deps = install_wheel_to_fsroot(whl, fsroot, local_dists, set())
        log(f"Installed local wheel {whl.name} ({canon}=={ver})")
        if not no_deps:
            for d in deps:
                dc = canonicalize_name(d.name)
                merged_specs[dc] = merged_specs.get(dc, SpecifierSet()) & d.specifier
                merged_extras.setdefault(dc, set()).update(d.extras)
                req_queue.append(d)

    if no_deps:
        merged_queue = []
        seen_top: set[str] = set()
        for r in req_queue:
            c = canonicalize_name(r.name)
            if c not in seen_top and not local_wheels:
                seen_top.add(c)
                merged_queue.append(c)
        req_names = merged_queue
    else:
        req_names = None

    # Resolve transitive requirements breadth-first with combined specifiers
    pending: list[str] = []
    for r in req_queue:
        c = canonicalize_name(r.name)
        if c not in pending:
            pending.append(c)

    while pending:
        canon = pending.pop(0)
        spec = merged_specs.get(canon, SpecifierSet())
        extras = merged_extras.get(canon, set())
        allow_pre = bool(spec.prereleases)

        # Check local_dists first, then apt_dists
        satisfied = False
        if canon not in top_ignore:
            if canon in local_dists and spec.contains(local_dists[canon][0], prereleases=allow_pre):
                satisfied = True
            elif canon in apt_dists and spec.contains(apt_dists[canon][0], prereleases=allow_pre):
                satisfied = True

        if satisfied:
            continue

        whl = find_best_local_wheel(wheelhouse, canon, spec)
        if whl is None:
            whl = download_best_wheel(wheelhouse, canon, spec)
        if whl is None:
            log(f"No binary arm64/py3 wheel for {canon}{spec} -> fallback to chroot pip3")
            return FALLBACK_EXIT

        # Clear top_ignore once installed
        top_ignore.discard(canon)
        _, ver, deps = install_wheel_to_fsroot(whl, fsroot, local_dists, extras)
        log(f"Installed {whl.name} ({canon}=={ver})")
        if not no_deps:
            for d in deps:
                dc = canonicalize_name(d.name)
                merged_specs[dc] = merged_specs.get(dc, SpecifierSet()) & d.specifier
                merged_extras.setdefault(dc, set()).update(d.extras)
                # Re-check whether dc needs install/downgrade under tightened spec
                dc_spec = merged_specs[dc]
                dc_pre = bool(dc_spec.prereleases)
                dc_ok = (
                    (dc in local_dists and dc_spec.contains(local_dists[dc][0], prereleases=dc_pre))
                    or (dc in apt_dists and dc_spec.contains(apt_dists[dc][0], prereleases=dc_pre))
                )
                if not dc_ok and dc not in pending:
                    pending.append(dc)

    return 0


def cmd_uninstall(args: list[str], fsroot: Path) -> int:
    pkgs = [a for a in args if not a.startswith("-")]
    local_dir = fsroot / "usr/local/lib/python3.13/dist-packages"
    local_dists = scan_dists(local_dir)
    for p in pkgs:
        canon = canonicalize_name(p)
        if canon in local_dists:
            ver, dpath = local_dists[canon]
            uninstall_dist(dpath, local_dir)
            log(f"Uninstalled {canon}=={ver} from {local_dir}")
        else:
            log(f"Package {canon} not in local dist-packages; skipping uninstall")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(add_help=False)
    ap.add_argument("--fsroot", required=True)
    ap.add_argument("--wheelhouse", required=True)
    known, rest = ap.parse_known_args()
    if not rest:
        return FALLBACK_EXIT

    sub = rest[0]
    fsroot = Path(known.fsroot)
    wheelhouse = Path(known.wheelhouse)

    if sub == "install":
        return cmd_install(rest[1:], fsroot, wheelhouse)
    if sub == "uninstall":
        return cmd_uninstall(rest[1:], fsroot)
    log(f"Unsupported subcommand {sub!r} -> fallback to chroot pip3")
    return FALLBACK_EXIT


if __name__ == "__main__":
    sys.exit(main())
HOST_PIP_PY_EOF
sudo chmod 644 "$STAGE/sonic_host_pip.py"

sudo rm -rf "${DEST}.bak"
if [[ -d "$DEST" ]]; then
    sudo mv "$DEST" "${DEST}.bak"
fi
sudo mv "$STAGE" "$DEST"
sudo rm -rf "${DEST}.bak"
sudo chmod -R a+rX "$DEST"

sudo tee "$BIN_DIR/sonic-host-pip" > /dev/null << 'PIPWRAP'
#!/bin/sh
unset LD_PRELOAD LD_LIBRARY_PATH
export PYTHONHOME=/opt/sonic-x86-pip/usr/local
export SSL_CERT_FILE=/opt/sonic-x86-pip/etc/ssl/certs/ca-certificates.crt
exec /opt/sonic-x86-pip/lib/ld-musl-x86_64.so.1 \
  --library-path /opt/sonic-x86-pip/lib:/opt/sonic-x86-pip/usr/lib:/opt/sonic-x86-pip/usr/local/lib \
  /opt/sonic-x86-pip/usr/local/bin/python3 \
  /opt/sonic-x86-pip/sonic_host_pip.py "$@"
PIPWRAP
sudo chmod 755 "$BIN_DIR/sonic-host-pip"

PYTHONHOME="$DEST/usr/local" \
SSL_CERT_FILE="$DEST/etc/ssl/certs/ca-certificates.crt" \
"$DEST/lib/ld-musl-x86_64.so.1" \
  --library-path "$DEST/lib:$DEST/usr/lib:$DEST/usr/local/lib" \
  "$DEST/usr/local/bin/python3" -c 'import sys, pip, installer, packaging, ssl; print("OK:", sys.version.split()[0], "pip", pip.__version__, "installer", installer.__version__, "packaging", packaging.__version__)'
