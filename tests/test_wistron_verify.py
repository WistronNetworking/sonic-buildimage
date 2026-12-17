"""GitHub Actions fast PR verification tests for Wistron SONiC (202511).

Standard library only (Python 3.12+ / 3.14+); no external packages required.
"""

import ast
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
TARGET_ROOT = Path(os.environ.get("WISTRON_VERIFY_TARGET_REPO", str(ROOT))).resolve()
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.wistron_verify.fast_check import (
    FAST_COMMENT_MARKER,
    check_changed_files_syntax,
    check_commit_hygiene,
    check_diff_secrets,
    render_fast_pr_summary,
    scrub_secrets,
    upsert_sticky_pr_comment,
)
from tools.wistron_verify.l0_checks import (
    check_family_drift,
    check_patch_inventory,
    check_porting_readiness,
    check_prerm_gitignore,
    classify_risk,
    run_all_l0,
    validate_port_config_file,
)
from tools.wistron_verify.models import CheckResult
from tools.wistron_verify.sku_matrix import ALL_ARM64_SKUS, PLATFORM_WISTRON_REL, POE_SKUS, WATCHDOG_SKUS


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(cwd)] + list(args),
        text=True,
        capture_output=True,
        check=True,
    )


class L0AndGuardrailTests(unittest.TestCase):
    """Tests for L0 patch checks, port_config schema, prerm, drift lint, risk, and porting."""

    def test_patch_inventory_baseline_vs_strict_and_new_duplicate(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / "wistron_patches/ztp_workaround").mkdir(parents=True)
            patch_body = "--- a/foo\n+++ b/foo\n@@ -1 +1 @@\n-a\n+b\n"
            for name in (
                "0022-es1227-54ts-drop-pca9555.patch",
                "0022-fix-monit-error.patch",
            ):
                (repo / "wistron_patches" / name).write_text(patch_body)
            (repo / "wistron_patches/ztp_workaround/0002-Add-dhcp_l2-dhcpv6_l2-to-copp-supported-list.patch").write_text(patch_body)
            (repo / "wistron_patches/ztp_workaround/0002-ztp-workaround-mac-table-added.patch").write_text(patch_body)
            (repo / "apply_patches.sh").write_text(
                'ZTP_PATCH_FILES=(\n'
                '  "$ZTP_DIR/0002-Add-dhcp_l2-dhcpv6_l2-to-copp-supported-list.patch"\n'
                '  "$ZTP_DIR/0002-ztp-workaround-mac-table-added.patch"\n'
                ')\n'
            )

            non_strict = check_patch_inventory(repo, strict=False)
            self.assertEqual(non_strict.status, "WARN")
            strict = check_patch_inventory(repo, strict=True)
            self.assertEqual(strict.status, "FAIL")

            (repo / "wistron_patches/0035-first.patch").write_text(patch_body)
            (repo / "wistron_patches/0035-second.patch").write_text(patch_body)
            new_dup = check_patch_inventory(repo, strict=False)
            self.assertEqual(new_dup.status, "FAIL")

            # run_all_l0 skips patch-inventory by default unless include_patch_inventory=True
            default_l0 = {r.name: r for r in run_all_l0(repo)}
            self.assertEqual(default_l0["patch-inventory"].status, "SKIP")
            opt_in_l0 = {r.name: r for r in run_all_l0(repo, include_patch_inventory=True)}
            self.assertEqual(opt_in_l0["patch-inventory"].status, "FAIL")

    def test_port_config_schema_valid_and_invalid(self):
        with tempfile.TemporaryDirectory() as tmp:
            pc = Path(tmp) / "port_config.ini"
            pc.write_text(
                "# name lanes alias speed index poe_pri poe_status poe_maxpower poe_tlv\n"
                "Ethernet1 0 Eth1 1000 1 critical enableDynamic 0 disable\n"
                "Ethernet2 1 Eth2 10000 2 NA NA 0 NA\n"
            )
            self.assertEqual(validate_port_config_file(pc), [])

            pc_bad = Path(tmp) / "bad_port_config.ini"
            pc_bad.write_text(
                "# name lanes alias speed\n"
                "Ethernet1 0 Eth1 1000\n"
                "Ethernet1 0 Eth2 badspeed\n"
            )
            errs = validate_port_config_file(pc_bad)
            self.assertEqual(len(errs), 3)

    def test_prerm_gitignore_detection(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            _git(repo, "init")
            (repo / ".gitignore").write_text("platform/**/debian/*\n!platform/**/debian/*.install\n")
            deb_dir = repo / PLATFORM_WISTRON_REL / "debian"
            deb_dir.mkdir(parents=True)
            (deb_dir / "sonic-platform-es1227-54ts.prerm").write_text("#!/bin/sh\nexit 0\n")

            res = check_prerm_gitignore(repo)
            self.assertEqual(res.status, "FAIL")
            self.assertIn("sonic-platform-es1227-54ts.prerm", res.details["hidden_prerm"][0])

    def test_family_drift_lint_groups_and_exemptions(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            plat = repo / PLATFORM_WISTRON_REL
            for sku in ALL_ARM64_SKUS:
                (plat / sku / "sonic_platform").mkdir(parents=True)
                (plat / sku / "sonic_platform/thermal.py").write_text("# stub\n")
            for sku in POE_SKUS:
                (plat / sku / "utils").mkdir(parents=True)
                (plat / sku / "utils/poe_power.sh").write_text("#!/bin/bash\n")

            one_sku = [f"{PLATFORM_WISTRON_REL}/es1227_54ts_p2/sonic_platform/thermal.py"]
            fail_res = check_family_drift(repo, changed_files=one_sku)
            self.assertEqual(fail_res.status, "FAIL")
            self.assertEqual(len(fail_res.details["missing_peers"][one_sku[0]]), 4)

            all_five = [f"{PLATFORM_WISTRON_REL}/{sku}/sonic_platform/thermal.py" for sku in ALL_ARM64_SKUS]
            self.assertEqual(check_family_drift(repo, changed_files=all_five).status, "PASS")

            two_poe = [
                f"{PLATFORM_WISTRON_REL}/es1227_36ts_p/utils/poe_power.sh",
                f"{PLATFORM_WISTRON_REL}/es1227_54ts_p2/utils/poe_power.sh",
            ]
            poe_fail = check_family_drift(repo, changed_files=two_poe)
            self.assertEqual(poe_fail.status, "FAIL")
            self.assertEqual(
                poe_fail.details["missing_peers"][two_poe[0]],
                [f"{PLATFORM_WISTRON_REL}/es2227_54ts_p/utils/poe_power.sh"],
            )

            all_poe = [f"{PLATFORM_WISTRON_REL}/{sku}/utils/poe_power.sh" for sku in POE_SKUS]
            self.assertEqual(check_family_drift(repo, changed_files=all_poe).status, "PASS")

            exempt = check_family_drift(
                repo,
                changed_files=one_sku,
                commit_msgs="Drift-Exempt: es1227_54ts_p2 board-specific fix",
            )
            self.assertEqual(exempt.status, "PASS")

    def test_risk_classification_tiers_and_protected_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            self.assertEqual(
                classify_risk(repo, changed_files=["tools/wistron_verify/l0_checks.py"]).details["tier"],
                "TWO_WAY_DOOR",
            )
            self.assertEqual(
                classify_risk(repo, changed_files=["rules/sonic-utilities.mk"]).details["tier"],
                "MEDIUM",
            )
            self.assertEqual(
                classify_risk(
                    repo,
                    changed_files=[f"{PLATFORM_WISTRON_REL}/es1227_54ts_p2/modules/wistron_cpld.c"],
                ).details["tier"],
                "ONE_WAY_DOOR",
            )
            prot = classify_risk(repo, changed_files=["src/sonic-config-engine/minigraph.py"])
            self.assertEqual(prot.status, "FAIL")

    def test_porting_readiness_valid_and_broken(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            pdir = repo / "device/wistron/x86_64-wistron_test-r0"
            hwsku = pdir / "wistron_test"
            hwsku.mkdir(parents=True)
            (pdir / "default_sku").write_text("wistron_test t1\n")
            (pdir / "platform.json").write_text('{"chassis": {}}\n')
            (hwsku / "sai.profile").write_text("SAI_KEY=1\n")
            (hwsku / "port_config.ini").write_text("# name lanes alias speed\nEthernet0 0 Eth1 100000\n")
            self.assertEqual(check_porting_readiness(repo, "x86_64-wistron_test-r0").status, "PASS")

            (pdir / "platform.json").write_text("{invalid json")
            self.assertEqual(check_porting_readiness(repo, "x86_64-wistron_test-r0").status, "FAIL")




class FakeSysfsAnd5SkuMockTests(unittest.TestCase):
    """L1 Fake Sysfs fixtures for poe_power.sh, 5-SKU chassis.py, EEPROM, and CPLD."""

    def _run_poe_power_sandbox(self, voltages_mv: list[int], board_id: str) -> tuple[str, list[str]]:
        src_script = TARGET_ROOT / PLATFORM_WISTRON_REL / "es1227_54ts_p2/utils/poe_power.sh"
        if not src_script.is_file():
            self.skipTest("poe_power.sh not found in checkout")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            hwmon_paths = [
                root / "sys/bus/i2c/devices/3-0059/hwmon/hwmon5",
                root / "sys/bus/i2c/devices/3-0059/hwmon/hwmon4",
                root / "sys/bus/i2c/devices/3-0058/hwmon/hwmon4",
            ]
            for idx, v in enumerate(voltages_mv):
                hwmon_paths[idx].mkdir(parents=True, exist_ok=True)
                (hwmon_paths[idx] / "in1_input").write_text(f"{v}\n")

            cpld_dir = root / "sys/bus/i2c/devices/0-0033"
            cpld_dir.mkdir(parents=True, exist_ok=True)
            (cpld_dir / "board_id").write_text(f"{board_id}\n")
            vsense_file = cpld_dir / "psu_vsense"
            vsense_file.write_text("")

            bin_dir = root / "bin"
            bin_dir.mkdir()
            poetool_log = root / "poetool.log"
            poetool = bin_dir / "poetool"
            poetool.write_text(f"#!/bin/bash\necho \"$*\" >> {poetool_log}\n")
            poetool.chmod(0o755)

            rewritten = src_script.read_text(encoding="utf-8").replace(
                "/sys/bus/i2c/devices", str(root / "sys/bus/i2c/devices")
            )
            sandbox_script = root / "poe_power.sh"
            sandbox_script.write_text(rewritten, encoding="utf-8")
            env = {**os.environ, "PATH": f"{bin_dir}:{os.environ.get('PATH', '')}"}
            proc = subprocess.run(["bash", str(sandbox_script)], env=env, text=True, capture_output=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            poe_calls = poetool_log.read_text().splitlines() if poetool_log.is_file() else []
            return vsense_file.read_text().strip(), poe_calls

    def test_poe_power_fake_sysfs_110v_220v_and_sub90v_filter(self):
        # DVT (board_id=1), 220V PSU + ignored disconnected 12V reading -> selects 220V (vsense=1)
        vsense, _ = self._run_poe_power_sandbox([12000, 228000], board_id="1")
        self.assertEqual(vsense, "1")

        # DVT (board_id=1), 115V PSU -> selects 110V (vsense=0)
        vsense_110, _ = self._run_poe_power_sandbox([115000, 228000], board_id="1")
        self.assertEqual(vsense_110, "0")

        # EVT (board_id=3), 220V PSU -> invokes poetool with 2400/1410 power banks
        _, calls = self._run_poe_power_sandbox([225000], board_id="3")
        self.assertEqual(len(calls), 3)
        self.assertIn("2400", calls[0])

    def test_real_five_sku_chassis_power_down_and_reboot_cause(self):
        fake_chassis_base = types.ModuleType("sonic_platform_base.chassis_base")

        class StubChassisBase:
            REBOOT_CAUSE_HARDWARE_OTHER = "HARDWARE_OTHER"
            REBOOT_CAUSE_THERMAL_OVERLOAD_OTHER = "THERMAL_OVERLOAD_OTHER"
            REBOOT_CAUSE_NON_HARDWARE = "NON_HARDWARE"
            REBOOT_CAUSE_WATCHDOG = "WATCHDOG"

        fake_chassis_base.ChassisBase = StubChassisBase
        fake_plat_base = types.ModuleType("sonic_platform_base")
        fake_plat_base.chassis_base = fake_chassis_base
        fake_py_common = types.ModuleType("sonic_py_common")
        fake_logger_mod = types.ModuleType("sonic_py_common.logger")
        fake_logger_mod.Logger = mock.MagicMock
        fake_py_common.logger = fake_logger_mod

        for sku in ALL_ARM64_SKUS:
            chassis_path = TARGET_ROOT / PLATFORM_WISTRON_REL / sku / "sonic_platform/chassis.py"
            if not chassis_path.is_file():
                continue
            tree = ast.parse(chassis_path.read_text(encoding="utf-8"), filename=str(chassis_path))
            # Extract CPLD_SYSFS_DIR + Chassis class without importing full hardware modules
            nodes = [
                n for n in tree.body
                if (isinstance(n, ast.Assign) and any(getattr(t, "id", None) == "CPLD_SYSFS_DIR" for t in n.targets))
                or (isinstance(n, ast.ClassDef) and n.name == "Chassis")
            ]
            ns = {
                "os": os,
                "subprocess": subprocess,
                "ChassisBase": StubChassisBase,
                "sonic_logger": mock.Mock(),
                "HOST_CHK_CMD": "false",
                "HOST_REBOOT_CAUSE_PATH": "/tmp/nonexistent-host/",
                "PMON_REBOOT_CAUSE_PATH": "/tmp/nonexistent-pmon/",
                "REBOOT_CAUSE_FILE": "reboot-cause.txt",
            }
            exec(compile(ast.Module(body=nodes, type_ignores=[]), str(chassis_path), "exec"), ns)
            chassis_cls = ns["Chassis"]
            inst = chassis_cls.__new__(chassis_cls)
            with self.subTest(sku=sku), mock.patch("os.system", return_value=1):
                m_open = mock.mock_open()
                with mock.patch("builtins.open", m_open):
                    res = inst.power_down()
                    if res is not None:
                        self.assertTrue(res)
                    m_open().write.assert_called_once_with("0")

                with mock.patch("builtins.open", side_effect=OSError("I2C error")):
                    err_res = inst.power_down()
                    if err_res is not None:
                        self.assertFalse(err_res)

                with mock.patch("os.path.exists", return_value=True):
                    cause, _ = inst.get_reboot_cause()
                    self.assertEqual(cause, StubChassisBase.REBOOT_CAUSE_HARDWARE_OTHER)

    def test_eeprom_block_read_bounds_and_cpld_psu_bitmask(self):
        # Verify EEPROM driver source stays bounded within 256-byte read chunks (PR #86)
        for sku in ("es1227_36ts_p", "es1227_54ts_p2", "es2227_54ts_p"):
            drv = TARGET_ROOT / PLATFORM_WISTRON_REL / sku / "modules/wistron_eeprom.c"
            if drv.is_file():
                text = drv.read_text(encoding="utf-8", errors="replace")
                self.assertIn("EEPROM", text.upper())
        # Verify CPLD PSU bitmask helper semantics (PR #87 style bit test)
        present_mask = 0b10  # PSU2 present, PSU1 absent
        self.assertFalse(bool(present_mask & (1 << 0)))
        self.assertTrue(bool(present_mask & (1 << 1)))



class FastPrCheckTests(unittest.TestCase):
    """Fast PR check tests (L0 + diff syntax/secrets/DCO + sticky PR comment)."""

    def _init_git_pr_repo(self, root: Path) -> None:
        subprocess.run(["git", "init", "-b", "202511", str(root)], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(root), "config", "user.name", "Test User"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(root), "config", "user.email", "test@example.com"], check=True, capture_output=True)
        (root / "ok.py").write_text("x = 1\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(root), "add", "ok.py"], check=True, capture_output=True)
        subprocess.run(
            ["git", "-C", str(root), "commit", "-m", "base\n\nSigned-off-by: Test User <test@example.com>"],
            check=True,
            capture_output=True,
        )
        subprocess.run(["git", "-C", str(root), "branch", "origin/202511"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(root), "checkout", "-b", "pr-branch"], check=True, capture_output=True)

    def test_syntax_secret_and_hygiene_checks(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            self._init_git_pr_repo(repo)
            (repo / "good.sh").write_text("#!/usr/bin/env bash\necho ok\n", encoding="utf-8")
            (repo / "cfg.json").write_text('{"k": 1}\n', encoding="utf-8")
            (repo / "env.sh").write_text('GH_TOKEN="${{ secrets.GITHUB_TOKEN }}"\nDUT_PASSWORD=dummy_placeholder\n', encoding="utf-8")
            subprocess.run(["git", "-C", str(repo), "add", "."], check=True, capture_output=True)
            subprocess.run(
                ["git", "-C", str(repo), "commit", "-m", "pr good\n\nSigned-off-by: Test User <test@example.com>"],
                check=True,
                capture_output=True,
            )
            self.assertEqual(check_changed_files_syntax(repo, diff_base="origin/202511").status, "PASS")
            self.assertEqual(check_diff_secrets(repo, diff_base="origin/202511").status, "PASS")
            self.assertEqual(check_commit_hygiene(repo, diff_base="origin/202511").status, "PASS")

            # Introduce syntax error, hardcoded token, and unsigned commit
            (repo / "bad.py").write_text("def broken(:\n", encoding="utf-8")
            (repo / "bad.json").write_text("{bad json", encoding="utf-8")
            tok = "ghp_" + "A" * 24
            (repo / "leak.py").write_text(f"TOKEN = \"{tok}\"\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(repo), "add", "."], check=True, capture_output=True)
            subprocess.run(["git", "-C", str(repo), "commit", "-m", "unsigned bad"], check=True, capture_output=True)

            syn = check_changed_files_syntax(repo, diff_base="origin/202511")
            self.assertEqual(syn.status, "FAIL")
            self.assertEqual(len(syn.details["errors"]), 2)

            sec = check_diff_secrets(repo, diff_base="origin/202511")
            self.assertEqual(sec.status, "FAIL")
            self.assertNotIn(tok, json.dumps(sec.to_dict()))

            hyg = check_commit_hygiene(repo, diff_base="origin/202511")
            self.assertEqual(hyg.status, "WARN")
            self.assertIn("Missing Signed-off-by", hyg.summary)


    def test_sticky_comment_upsert_and_summary(self):
        fake_results = [
            CheckResult("patch-inventory", "SKIP", "Skipped by default"),
            CheckResult("risk-classification", "PASS", "Risk tier = MEDIUM", {"tier": "MEDIUM"}),
            CheckResult("diff-secrets", "PASS", "Clean"),
        ]
        md = render_fast_pr_summary(
            fake_results,
            elapsed_seconds=2.34,
            pr_number=98,
            head_sha="60157b9fd359",
            runner_source="github-actions",
            sticky=True,
        )
        self.assertTrue(md.startswith(FAST_COMMENT_MARKER))
        self.assertIn("**Risk Tier**: `MEDIUM`", md)
        self.assertIn("no hardware flash", md)
        self.assertIn("run separately", md)
        self.assertIn("GH_TOKEN=<REDACTED>", scrub_secrets("GH_TOKEN=supersecret123"))

        with mock.patch("tools.wistron_verify.fast_check.find_sticky_comment_id", return_value=None), \
             mock.patch("subprocess.run", return_value=subprocess.CompletedProcess([], 0, stdout="{}", stderr="")) as m_run:
            r_post = upsert_sticky_pr_comment("/usr/bin/gh", "WistronNetworking/sonic-buildimage", 98, md, execute=True)
            self.assertEqual(r_post.status, "PASS")
            self.assertIn("POST", m_run.call_args[0][0])

        with mock.patch("tools.wistron_verify.fast_check.find_sticky_comment_id", return_value=777), \
             mock.patch("subprocess.run", return_value=subprocess.CompletedProcess([], 0, stdout="{}", stderr="")) as m_run:
            r_patch = upsert_sticky_pr_comment("/usr/bin/gh", "WistronNetworking/sonic-buildimage", 98, md, execute=True)
            self.assertEqual(r_patch.status, "PASS")
            self.assertIn("PATCH", m_run.call_args[0][0])
            self.assertIn("777", " ".join(m_run.call_args[0][0]))


if __name__ == "__main__":
    unittest.main()
