"""L0 static checks, Family Drift Lint, risk classification, and porting checks."""

import ast
from collections import defaultdict
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import warnings

from .models import CheckResult
from .sku_matrix import (
    ALL_ARM64_SKUS,
    BASELINE_DUPLICATE_PATCH_PREFIXES,
    DEVICE_WISTRON_REL,
    NON_POE_SKUS,
    PLATFORM_WISTRON_REL,
    POE_SKUS,
    PROTECTED_FILES,
    WATCHDOG_SKUS,
)

PATCH_NAME_RE = re.compile(r"^(\d{4})-(.+)\.patch$")
ZTP_ARRAY_RE = re.compile(r"ZTP_PATCH_FILES=\((.*?)\)", re.DOTALL)
DIFF_GIT_RE = re.compile(r"^diff --git a/(.+?) b/(.+)$")

POE_PRI_VALUES = frozenset({"critical", "high", "low", "na"})
POE_STATUS_VALUES = frozenset({"enabledynamic", "enablestatic", "enable", "disable", "na"})
POE_TLV_VALUES = frozenset({"enable", "disable", "na"})


def _categorize_patch(name: str, is_ztp: bool) -> str:
    """Classify a patch filename into a Wistron maintenance layer."""
    if is_ztp:
        return "ztp-workaround"
    lower = name.lower()
    if "dts" in lower:
        return "platform-dts"
    if any(tok in lower for tok in ("trixie", "py313", "6.12", "cargo", "pip-record", "debian-rules")):
        return "trixie-compat"
    if any(tok in lower for tok in ("swss", "pmon", "sairedis", "sfputil", "xcvrd", "eventd", "monit", "watchdog", "copp")):
        return "swss-pmon"
    return "other"


def _scan_patch_dir(directory: Path, label: str, strict: bool) -> dict:
    """Scan a single patch directory for numbering, headers, and whitespace."""
    prefixes: dict[str, list[str]] = defaultdict(list)
    categories: dict[str, list[str]] = defaultdict(list)
    invalid_headers: list[str] = []
    trailing_ws: list[str] = []
    files = sorted(p for p in directory.glob("[0-9][0-9][0-9][0-9]-*.patch") if p.is_file())

    for p in files:
        match = PATCH_NAME_RE.match(p.name)
        if not match:
            continue
        prefixes[match.group(1)].append(p.name)
        categories[_categorize_patch(p.name, label == "ztp_workaround")].append(p.name)

        text = p.read_text(encoding="utf-8", errors="replace")
        lines = text.splitlines()
        has_hunk = any(ln.startswith("@@ ") for ln in lines)
        has_headers = any(ln.startswith("--- ") for ln in lines) and any(ln.startswith("+++ ") for ln in lines)
        if not (has_hunk and has_headers):
            invalid_headers.append(p.name)

        ws_lines = [
            idx + 1
            for idx, ln in enumerate(lines)
            if ln.startswith("+") and not ln.startswith("+++ ") and ln[1:].endswith((" ", "\t"))
        ]
        if ws_lines:
            trailing_ws.append(f"{p.name} (lines {ws_lines[:5]}{'...' if len(ws_lines) > 5 else ''})")

    baseline_dups = []
    new_dups = []
    for prefix, names in sorted(prefixes.items()):
        if len(names) > 1:
            entry = {"prefix": prefix, "files": names}
            if (label, prefix) in BASELINE_DUPLICATE_PATCH_PREFIXES and not strict:
                baseline_dups.append(entry)
            else:
                new_dups.append(entry)

    return {
        "count": len(files),
        "categories": dict(categories),
        "baseline_duplicates": baseline_dups,
        "new_duplicates": new_dups,
        "invalid_headers": invalid_headers,
        "trailing_whitespace": trailing_ws,
    }


def _parse_ztp_patch_files(apply_script: Path) -> list[str]:
    """Extract ZTP_PATCH_FILES entries from apply_patches.sh."""
    if not apply_script.is_file():
        return []
    content = apply_script.read_text(encoding="utf-8", errors="replace")
    match = ZTP_ARRAY_RE.search(content)
    if not match:
        return []
    entries = []
    for raw in re.findall(r'"([^"]+)"', match.group(1)):
        resolved = raw.replace("$ZTP_DIR", "wistron_patches/ztp_workaround")
        resolved = resolved.replace("$PATCH_DIR", "wistron_patches")
        entries.append(resolved)
    return entries


def check_patch_inventory(repo_root: Path, strict: bool = False) -> CheckResult:
    """Validate patch prefix uniqueness, ZTP references, diff headers, and whitespace."""
    patches_dir = repo_root / "wistron_patches"
    if not patches_dir.is_dir():
        return CheckResult("patch-inventory", "FAIL", "Missing wistron_patches directory")

    reg = _scan_patch_dir(patches_dir, "wistron_patches", strict)
    ztp_dir = patches_dir / "ztp_workaround"
    ztp = _scan_patch_dir(ztp_dir, "ztp_workaround", strict) if ztp_dir.is_dir() else {
        "count": 0, "categories": {}, "baseline_duplicates": [], "new_duplicates": [],
        "invalid_headers": [], "trailing_whitespace": [],
    }

    missing_ztp_refs = [
        ref for ref in _parse_ztp_patch_files(repo_root / "apply_patches.sh")
        if not (repo_root / ref).is_file()
    ]

    failures = []
    warnings_list = []
    for label, scan in (("wistron_patches", reg), ("ztp_workaround", ztp)):
        if scan["new_duplicates"]:
            failures.append(f"{label} duplicate prefixes: {scan['new_duplicates']}")
        if scan["invalid_headers"]:
            failures.append(f"{label} invalid diff headers: {scan['invalid_headers']}")
        if scan["baseline_duplicates"]:
            warnings_list.append(f"{label} baseline duplicate prefixes: {scan['baseline_duplicates']}")
        if scan["trailing_whitespace"]:
            msg = f"{label} trailing whitespace in added lines: {scan['trailing_whitespace']}"
            (failures if strict else warnings_list).append(msg)

    if missing_ztp_refs:
        failures.append(f"apply_patches.sh missing ZTP targets: {missing_ztp_refs}")

    status = "FAIL" if failures else ("WARN" if warnings_list else "PASS")
    summary = (
        f"Scanned {reg['count']} regular + {ztp['count']} ZTP patches; "
        f"{len(failures)} error(s), {len(warnings_list)} warning(s)"
    )
    return CheckResult(
        "patch-inventory",
        status,
        summary,
        {
            "regular": reg,
            "ztp_workaround": ztp,
            "missing_ztp_refs": missing_ztp_refs,
            "failures": failures,
            "warnings": warnings_list,
        },
    )


def _extract_patch_targets(patch_text: str) -> tuple[list[str], set[str]]:
    """Return all touched repo-relative paths and newly created paths in a unified diff."""
    targets: list[str] = []
    created: set[str] = set()
    prev_minus = ""
    for line in patch_text.splitlines():
        m = DIFF_GIT_RE.match(line)
        if m:
            if m.group(2) not in targets:
                targets.append(m.group(2))
            continue
        if line.startswith("--- "):
            prev_minus = line[4:].split("\t", 1)[0].strip()
        elif line.startswith("+++ "):
            plus_path = line[4:].split("\t", 1)[0].strip()
            rel = plus_path[2:] if plus_path.startswith("b/") else plus_path
            if rel != "/dev/null":
                if rel not in targets:
                    targets.append(rel)
                if prev_minus == "/dev/null":
                    created.add(rel)
    return targets, created


def _dry_run_single_patch(repo_root: Path, patch_file: Path) -> str:
    """Test a patch non-destructively in a temp copy. Returns 'checked', 'skipped', or error msg."""
    patch_text = patch_file.read_text(encoding="utf-8", errors="replace")
    targets, created = _extract_patch_targets(patch_text)
    if not targets:
        return f"No targets found in {patch_file.name}"
    needed = [t for t in targets if t not in created]
    if any(not (repo_root / t).is_file() for t in needed):
        return "skipped"

    with tempfile.TemporaryDirectory(prefix="wistron-patch-dryrun-") as tmpdir:
        tmp = Path(tmpdir)
        for rel in needed:
            dest = tmp / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(repo_root / rel, dest)

        for cmd in (
            ["patch", "-d", str(tmp), "-p1", "--dry-run", "--forward", "--batch"],
            ["patch", "-d", str(tmp), "-p1", "-R", "--dry-run", "--force"],
        ):
            proc = subprocess.run(cmd, input=patch_text, text=True, capture_output=True)
            if proc.returncode == 0:
                return "checked"
        return f"Patch dry-run failed for {patch_file.name}"


def check_apply_patches_script(repo_root: Path) -> CheckResult:
    """Validate apply_patches.sh syntax, help flag, and non-mutating patch dry-run."""
    script = repo_root / "apply_patches.sh"
    if not script.is_file():
        return CheckResult("apply-patches", "FAIL", "Missing apply_patches.sh")

    syntax = subprocess.run(["bash", "-n", str(script)], text=True, capture_output=True)
    if syntax.returncode != 0:
        return CheckResult("apply-patches", "FAIL", f"bash -n failed: {syntax.stderr.strip()}")

    help_run = subprocess.run(["bash", str(script), "-h"], cwd=repo_root, text=True, capture_output=True)
    if help_run.returncode != 0:
        return CheckResult("apply-patches", "FAIL", f"apply_patches.sh -h failed: {help_run.stderr.strip()}")

    patch_files = sorted((repo_root / "wistron_patches").glob("[0-9][0-9][0-9][0-9]-*.patch"))
    ztp_files = sorted((repo_root / "wistron_patches/ztp_workaround").glob("[0-9][0-9][0-9][0-9]-*.patch"))

    checked = 0
    skipped = 0
    errors: list[str] = []
    for pf in patch_files + ztp_files:
        outcome = _dry_run_single_patch(repo_root, pf)
        if outcome == "checked":
            checked += 1
        elif outcome == "skipped":
            skipped += 1
        else:
            errors.append(outcome)

    status = "FAIL" if errors else "PASS"
    summary = (
        f"apply_patches.sh syntax/help OK; non-mutating dry-run checked {checked} patch(es), "
        f"skipped {skipped} (submodule/uninitialized targets)"
    )
    return CheckResult(
        "apply-patches",
        status,
        summary,
        {"checked": checked, "skipped": skipped, "errors": errors},
    )


def validate_port_config_file(path: Path) -> list[str]:
    """Validate a single port_config.ini file against SONiC / Wistron schema rules."""
    errors: list[str] = []
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    header: list[str] | None = None
    data_rows: list[tuple[int, list[str]]] = []

    for lineno, raw in enumerate(lines, start=1):
        stripped = raw.strip()
        if not stripped:
            continue
        if stripped.startswith("#"):
            tokens = stripped.lstrip("#").strip().split()
            if header is None and {"name", "lanes", "alias"}.issubset(set(tokens)):
                header = tokens
            continue
        data_rows.append((lineno, stripped.split()))

    if header is None:
        return [f"{path}: missing header comment containing name, lanes, alias"]
    if not data_rows:
        return [f"{path}: no port rows found"]

    col_idx = {col: idx for idx, col in enumerate(header)}
    seen_names: set[str] = set()
    seen_lanes: set[str] = set()

    for lineno, cols in data_rows:
        if len(cols) != len(header):
            errors.append(f"{path}:{lineno}: expected {len(header)} columns, got {len(cols)}")
            continue
        name = cols[col_idx["name"]]
        lanes = cols[col_idx["lanes"]]
        if name in seen_names:
            errors.append(f"{path}:{lineno}: duplicate port name {name}")
        seen_names.add(name)
        if lanes in seen_lanes:
            errors.append(f"{path}:{lineno}: duplicate lanes {lanes}")
        seen_lanes.add(lanes)

        if "speed" in col_idx:
            speed = cols[col_idx["speed"]]
            if not speed.isdigit() or int(speed) <= 0:
                errors.append(f"{path}:{lineno}: invalid speed {speed!r}")
        if "poe_pri" in col_idx and cols[col_idx["poe_pri"]].lower() not in POE_PRI_VALUES:
            errors.append(f"{path}:{lineno}: invalid poe_pri {cols[col_idx['poe_pri']]!r}")
        if "poe_status" in col_idx and cols[col_idx["poe_status"]].lower() not in POE_STATUS_VALUES:
            errors.append(f"{path}:{lineno}: invalid poe_status {cols[col_idx['poe_status']]!r}")
        if "poe_maxpower" in col_idx:
            max_p = cols[col_idx["poe_maxpower"]]
            if not max_p.isdigit():
                errors.append(f"{path}:{lineno}: invalid poe_maxpower {max_p!r}")
        if "poe_tlv" in col_idx and cols[col_idx["poe_tlv"]].lower() not in POE_TLV_VALUES:
            errors.append(f"{path}:{lineno}: invalid poe_tlv {cols[col_idx['poe_tlv']]!r}")

    return errors


def check_port_configs(repo_root: Path) -> CheckResult:
    """Validate all port_config.ini files under device/wistron."""
    device_dir = repo_root / DEVICE_WISTRON_REL
    files = sorted(device_dir.rglob("port_config.ini")) if device_dir.is_dir() else []
    if not files:
        return CheckResult("port-config-schema", "FAIL", "No port_config.ini files found under device/wistron")

    all_errors: list[str] = []
    for f in files:
        for err in validate_port_config_file(f):
            all_errors.append(err.replace(str(repo_root) + "/", ""))

    status = "FAIL" if all_errors else "PASS"
    summary = f"Validated {len(files)} port_config.ini file(s); {len(all_errors)} error(s)"
    return CheckResult("port-config-schema", status, summary, {"files_checked": len(files), "errors": all_errors})


def _check_dts_brace_balance(patch_path: Path) -> str | None:
    """Verify added vs removed brace delta in a DTS patch is balanced."""
    added_delta = 0
    removed_delta = 0
    for line in patch_path.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith("+") and not line.startswith("+++ "):
            body = line[1:]
            added_delta += body.count("{") - body.count("}")
        elif line.startswith("-") and not line.startswith("--- "):
            body = line[1:]
            removed_delta += body.count("{") - body.count("}")
    if added_delta != removed_delta:
        return f"{patch_path.name}: unbalanced DTS braces (added delta={added_delta}, removed delta={removed_delta})"
    return None


def check_scripts_python_dts(repo_root: Path) -> CheckResult:
    """Run bash -n, optional shellcheck, Python ast.parse, and DTS structure checks."""
    plat_dir = repo_root / PLATFORM_WISTRON_REL
    dev_dir = repo_root / DEVICE_WISTRON_REL

    sh_files = sorted(
        list(plat_dir.rglob("*.sh") if plat_dir.is_dir() else [])
        + list(dev_dir.rglob("*.sh") if dev_dir.is_dir() else [])
    )
    py_files = sorted(
        list(plat_dir.rglob("*.py") if plat_dir.is_dir() else [])
        + list((repo_root / "tools/wistron_verify").rglob("*.py") if (repo_root / "tools/wistron_verify").is_dir() else [])
        + ([repo_root / "scripts/wistron_pr_fast_runner.py"] if (repo_root / "scripts/wistron_pr_fast_runner.py").is_file() else [])
        + list((repo_root / "tests").glob("test_wistron_*.py") if (repo_root / "tests").is_dir() else [])
    )
    dts_patches = sorted((repo_root / "wistron_patches").glob("*dts*.patch")) if (repo_root / "wistron_patches").is_dir() else []

    failures: list[str] = []
    warnings_list: list[str] = []

    shellcheck_bin = shutil.which("shellcheck")
    for sh in sh_files:
        rel = sh.relative_to(repo_root).as_posix()
        proc = subprocess.run(["bash", "-n", str(sh)], text=True, capture_output=True)
        if proc.returncode != 0:
            failures.append(f"bash -n {rel}: {proc.stderr.strip()}")
        if shellcheck_bin:
            sc = subprocess.run([shellcheck_bin, "-S", "warning", str(sh)], text=True, capture_output=True)
            if sc.returncode != 0:
                warnings_list.append(f"shellcheck {rel}: {sc.stdout.strip().splitlines()[0]}")

    for py in py_files:
        rel = py.relative_to(repo_root).as_posix()
        try:
            source = py.read_text(encoding="utf-8", errors="replace")
            with warnings.catch_warnings(record=True) as caught:
                warnings.simplefilter("always", SyntaxWarning)
                ast.parse(source, filename=rel)
            for w in caught:
                if issubclass(w.category, SyntaxWarning):
                    warnings_list.append(f"Python SyntaxWarning {rel}:{w.lineno}: {w.message}")
        except SyntaxError as exc:
            failures.append(f"Python SyntaxError {rel}:{exc.lineno}: {exc.msg}")

    for dp in dts_patches:
        err = _check_dts_brace_balance(dp)
        if err:
            failures.append(err)

    optional_tools = {
        "shellcheck": bool(shellcheck_bin),
        "dtc": bool(shutil.which("dtc")),
    }
    status = "FAIL" if failures else ("WARN" if warnings_list else "PASS")
    summary = (
        f"Checked {len(sh_files)} .sh, {len(py_files)} .py, {len(dts_patches)} DTS patch(es); "
        f"{len(failures)} error(s), {len(warnings_list)} warning(s)"
    )
    return CheckResult(
        "scripts-python-dts",
        status,
        summary,
        {
            "sh_count": len(sh_files),
            "py_count": len(py_files),
            "dts_patch_count": len(dts_patches),
            "optional_tools": optional_tools,
            "failures": failures,
            "warnings": warnings_list,
        },
    )


def check_prerm_gitignore(repo_root: Path) -> CheckResult:
    """Detect untracked *.prerm files hidden by .gitignore under sonic-platform-wistron/debian/."""
    debian_rel = f"{PLATFORM_WISTRON_REL}/debian/"
    if not (repo_root / debian_rel).is_dir():
        return CheckResult("prerm-gitignore", "SKIP", f"Missing {debian_rel}")

    proc = subprocess.run(
        ["git", "-C", str(repo_root), "status", "--ignored=matching", "--untracked-files=all", "--porcelain", "--", debian_rel],
        text=True,
        capture_output=True,
    )
    if proc.returncode != 0:
        return CheckResult("prerm-gitignore", "WARN", f"git status failed: {proc.stderr.strip()}")

    hidden_prerm = [
        ln[3:].strip()
        for ln in proc.stdout.splitlines()
        if ln.startswith("!! ") and ln.strip().endswith(".prerm")
    ]
    if hidden_prerm:
        return CheckResult(
            "prerm-gitignore",
            "FAIL",
            f"Found ignored *.prerm file(s) hidden from platform-wistron.dep: {hidden_prerm}",
            {
                "hidden_prerm": hidden_prerm,
                "fix_hint": "Use `git add -f <file>` or add `!platform/**/debian/*.prerm` to .gitignore.",
            },
        )
    return CheckResult("prerm-gitignore", "PASS", "No untracked *.prerm scripts hidden by .gitignore")


def _collect_changed_files(repo_root: Path, diff_base: str) -> tuple[list[str], str]:
    """Collect changed repo-relative paths across branch diff, staged, and unstaged trees."""
    paths: set[str] = set()
    commit_msgs = ""

    base_check = subprocess.run(
        ["git", "-C", str(repo_root), "rev-parse", "--verify", diff_base],
        text=True,
        capture_output=True,
    )
    if base_check.returncode == 0:
        diff_proc = subprocess.run(
            ["git", "-C", str(repo_root), "diff", "--name-only", f"{diff_base}...HEAD"],
            text=True,
            capture_output=True,
        )
        paths.update(ln.strip() for ln in diff_proc.stdout.splitlines() if ln.strip())
        log_proc = subprocess.run(
            ["git", "-C", str(repo_root), "log", f"{diff_base}..HEAD", "--format=%B"],
            text=True,
            capture_output=True,
        )
        commit_msgs = log_proc.stdout

    for extra_args in (["diff", "--cached", "--name-only"], ["diff", "--name-only"]):
        p = subprocess.run(["git", "-C", str(repo_root)] + extra_args, text=True, capture_output=True)
        paths.update(ln.strip() for ln in p.stdout.splitlines() if ln.strip())

    return sorted(paths), commit_msgs


def _match_sku_group(sku: str, rel_rest: str) -> tuple[tuple[str, ...], str] | None:
    """Return (peer_sku_group, normalized_template) if rel_rest is a shared multi-SKU file."""
    norm = rel_rest.replace(sku, "{sku}")
    if norm.startswith("utils/poe_") or norm == "poe_default_cfg.json":
        return POE_SKUS, norm
    if norm == "utils/sensor_conf.sh" or norm in (
        "platform_afi.json", "platform_afo.json", "sensors_afi.conf", "sensors_afo.conf"
    ):
        return NON_POE_SKUS, norm
    if norm in ("utils/{sku}-reboot-check", "service/{sku}-watchdog.service"):
        return WATCHDOG_SKUS, norm
    if (
        norm.startswith("sonic_platform/")
        or norm in (
            "utils/rst_button.py",
            "utils/sysled_health.py",
            "scripts/{sku}-init.sh",
            "scripts/{sku}_plt_setup.sh",
            "thermal_policy.json",
            "system_health_monitoring_config.json",
        )
        or (norm.startswith("modules/wistron_") and norm.endswith((".c", ".h")))
    ):
        return ALL_ARM64_SKUS, norm
    return None


def _load_drift_exemptions(repo_root: Path, exemptions_path: Path | None, commit_msgs: str) -> tuple[set[str], list[str]]:
    """Load exempted file paths or prefixes from .wistron-drift-ignore.json and commit messages."""
    exempt_paths: set[str] = set()
    reasons: list[str] = []
    cfg_path = exemptions_path or (repo_root / ".wistron-drift-ignore.json")
    if cfg_path.is_file():
        data = json.loads(cfg_path.read_text(encoding="utf-8"))
        for entry in data.get("exempt_files", []):
            exempt_paths.add(entry)
        if data.get("reason"):
            reasons.append(data["reason"])
    for ln in commit_msgs.splitlines():
        if ln.strip().startswith("Drift-Exempt:"):
            reasons.append(ln.strip()[len("Drift-Exempt:"):].strip())
    return exempt_paths, reasons


def check_family_drift(
    repo_root: Path,
    diff_base: str = "origin/202511",
    exemptions_path: Path | None = None,
    changed_files: list[str] | None = None,
    commit_msgs: str | None = None,
) -> CheckResult:
    """Enforce multi-SKU synchronization across All-5, PoE-3, NonPoE-2, and Watchdog-2 groups."""
    if changed_files is None:
        changed_files, detected_msgs = _collect_changed_files(repo_root, diff_base)
        if commit_msgs is None:
            commit_msgs = detected_msgs
    commit_msgs = commit_msgs or ""

    if not changed_files:
        return CheckResult("family-drift-lint", "PASS", "No changed files to inspect for SKU drift")

    exempt_paths, exempt_reasons = _load_drift_exemptions(repo_root, exemptions_path, commit_msgs)
    if any(r for r in exempt_reasons) and not exempt_paths:
        return CheckResult(
            "family-drift-lint",
            "PASS",
            f"Family drift exempted by commit/config: {exempt_reasons}",
            {"changed_files": changed_files, "exempt_reasons": exempt_reasons},
        )

    changed_set = set(changed_files)
    missing_peers: dict[str, list[str]] = {}

    plat_prefix = f"{PLATFORM_WISTRON_REL}/"
    dev_prefix = f"{DEVICE_WISTRON_REL}/arm64-wistron_"

    for path in changed_files:
        if path.startswith(plat_prefix):
            tail = path[len(plat_prefix):]
            parts = tail.split("/", 1)
            if len(parts) != 2 or parts[0] not in ALL_ARM64_SKUS:
                continue
            sku, rel_rest = parts
            matched = _match_sku_group(sku, rel_rest)
            if not matched:
                continue
            group, norm = matched
            for peer in group:
                candidate = f"{plat_prefix}{peer}/{norm.format(sku=peer)}"
                if (repo_root / candidate).is_file() and candidate not in changed_set and candidate not in exempt_paths:
                    missing_peers.setdefault(path, []).append(candidate)

        elif path.startswith(dev_prefix):
            tail = path[len(dev_prefix):]
            parts = tail.split("/", 1)
            if len(parts) != 2 or not parts[0].endswith("-r0"):
                continue
            sku = parts[0][:-3]
            if sku not in ALL_ARM64_SKUS:
                continue
            rel_rest = parts[1]
            matched = _match_sku_group(sku, rel_rest)
            if not matched:
                continue
            group, norm = matched
            for peer in group:
                candidate = f"{dev_prefix}{peer}-r0/{norm.format(sku=peer)}"
                if (repo_root / candidate).is_file() and candidate not in changed_set and candidate not in exempt_paths:
                    missing_peers.setdefault(path, []).append(candidate)

    if missing_peers:
        return CheckResult(
            "family-drift-lint",
            "FAIL",
            f"Multi-SKU drift detected for {len(missing_peers)} modified file(s)",
            {
                "missing_peers": missing_peers,
                "exemption_hint": "Update peer SKUs or add `Drift-Exempt: <reason>` to commit message / .wistron-drift-ignore.json.",
            },
        )
    return CheckResult(
        "family-drift-lint",
        "PASS",
        f"Checked {len(changed_files)} changed file(s); no missing peer SKU updates",
        {"changed_files": changed_files},
    )


def _classify_single_path(path: str) -> str:
    """Map a single repo-relative path to ONE_WAY_DOOR, MEDIUM, or TWO_WAY_DOOR."""
    if path in PROTECTED_FILES:
        return "ONE_WAY_DOOR"
    if (
        "/modules/" in path and path.endswith((".c", ".h"))
        or path.endswith(("thermal_actions.py", "thermal_conditions.py", "eeprom.py"))
        or (path.startswith("wistron_patches/") and any(
            tok in path.lower() for tok in ("dts", "i2c-lock-recovery", "swss", "sai")
        ))
        or path in ("src/sonic-linux-kernel", "src/sonic-sairedis", "src/sonic-swss")
        or path.startswith(("src/sonic-linux-kernel/", "src/sonic-sairedis/", "src/sonic-swss/"))
    ):
        return "ONE_WAY_DOOR"
    if (
        path.startswith(("rules/", "dockers/", ".github/workflows/", "device/wistron/x86_64-"))
        or "/debian/" in path
        or path in ("Makefile", "Makefile.work", "slave.mk")
        or re.match(r"^wistron_patches/001[5-9]-", path)
    ):
        return "MEDIUM"
    return "TWO_WAY_DOOR"


def classify_risk(
    repo_root: Path,
    diff_base: str = "origin/202511",
    changed_files: list[str] | None = None,
) -> CheckResult:
    """Classify changed files into Two-Way Door, Medium, or One-Way Door merge tiers."""
    if changed_files is None:
        changed_files, _ = _collect_changed_files(repo_root, diff_base)

    buckets: dict[str, list[str]] = {"ONE_WAY_DOOR": [], "MEDIUM": [], "TWO_WAY_DOOR": []}
    protected_hits: list[str] = []
    for path in changed_files:
        if path in PROTECTED_FILES:
            protected_hits.append(path)
        buckets[_classify_single_path(path)].append(path)

    if buckets["ONE_WAY_DOOR"]:
        tier = "ONE_WAY_DOOR"
        gate = "No auto-merge: Gemini 4 Neon (xhigh) draft + physical DUT verification + senior sign-off."
    elif buckets["MEDIUM"]:
        tier = "MEDIUM"
        gate = "Agent-led with human review: Gemini 4 Neon (high) + L0-L2 incremental build + diff summary."
    else:
        tier = "TWO_WAY_DOOR"
        gate = "High autonomy: Gemini 4 Neon (medium) + L0 & L1 green + morning commit sampling."

    status = "FAIL" if protected_hits else "PASS"
    summary = (
        f"Protected file(s) modified: {protected_hits}"
        if protected_hits
        else f"Risk tier = {tier} ({len(changed_files)} changed file(s))"
    )
    return CheckResult(
        "risk-classification",
        status,
        summary,
        {"tier": tier, "gate": gate, "protected_hits": protected_hits, "buckets": buckets},
    )


def check_porting_readiness(repo_root: Path, platform_name: str) -> CheckResult:
    """Validate HWSKU completeness, JSON configs, port_config.ini, and scripts for a platform."""
    plat_dir = repo_root / DEVICE_WISTRON_REL / platform_name
    if not plat_dir.is_dir():
        return CheckResult("porting-readiness", "FAIL", f"Platform directory not found: {plat_dir}")

    failures: list[str] = []
    warnings_list: list[str] = []

    default_sku_file = plat_dir / "default_sku"
    hwsku_dir: Path | None = None
    if not default_sku_file.is_file():
        failures.append("Missing default_sku file")
    else:
        tokens = default_sku_file.read_text(encoding="utf-8", errors="replace").strip().split()
        if not tokens:
            failures.append("Empty default_sku file")
        else:
            hwsku_dir = plat_dir / tokens[0]
            if not hwsku_dir.is_dir():
                failures.append(f"default_sku target directory missing: {tokens[0]}")

    if hwsku_dir and hwsku_dir.is_dir():
        if not (hwsku_dir / "sai.profile").is_file() and not (plat_dir / "sai.profile").is_file():
            warnings_list.append(f"No sai.profile found under {hwsku_dir.name}")

    port_configs = sorted(plat_dir.rglob("port_config.ini"))
    if not port_configs:
        failures.append("No port_config.ini found")
    for pc in port_configs:
        for err in validate_port_config_file(pc):
            failures.append(err.replace(str(repo_root) + "/", ""))

    json_files = sorted(plat_dir.rglob("*.json"))
    for jf in json_files:
        try:
            json.loads(jf.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            failures.append(f"Invalid JSON {jf.relative_to(repo_root).as_posix()}: {exc}")

    for py in sorted(plat_dir.rglob("*.py")):
        try:
            ast.parse(py.read_text(encoding="utf-8", errors="replace"), filename=str(py))
        except SyntaxError as exc:
            failures.append(f"Python SyntaxError {py.relative_to(repo_root).as_posix()}:{exc.lineno}: {exc.msg}")

    for sh in sorted(plat_dir.rglob("*.sh")):
        proc = subprocess.run(["bash", "-n", str(sh)], text=True, capture_output=True)
        if proc.returncode != 0:
            failures.append(f"bash -n {sh.relative_to(repo_root).as_posix()}: {proc.stderr.strip()}")

    status = "FAIL" if failures else ("WARN" if warnings_list else "PASS")
    summary = (
        f"Porting check for {platform_name}: {len(port_configs)} port_config.ini, "
        f"{len(json_files)} JSON file(s); {len(failures)} error(s), {len(warnings_list)} warning(s)"
    )
    return CheckResult(
        "porting-readiness",
        status,
        summary,
        {"platform": platform_name, "failures": failures, "warnings": warnings_list},
    )


def run_all_l0(
    repo_root: Path,
    diff_base: str = "origin/202511",
    strict: bool = False,
    include_patch_inventory: bool = False,
) -> list[CheckResult]:
    """Run L0 static checks plus Phase 2 Family Drift Lint and Risk classification."""
    patch_inv = (
        check_patch_inventory(repo_root, strict=strict)
        if include_patch_inventory
        else CheckResult(
            "patch-inventory",
            "SKIP",
            "Skipped by default (pass include_patch_inventory=True to run)",
        )
    )
    return [
        patch_inv,
        check_apply_patches_script(repo_root),
        check_port_configs(repo_root),
        check_scripts_python_dts(repo_root),
        check_prerm_gitignore(repo_root),
        check_family_drift(repo_root, diff_base=diff_base),
        classify_risk(repo_root, diff_base=diff_base),
    ]
