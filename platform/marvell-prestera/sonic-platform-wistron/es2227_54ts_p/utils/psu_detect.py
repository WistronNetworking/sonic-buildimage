import glob
import os
import subprocess
import syslog
import time

try:
    import sonic_platform
except ImportError:
    sonic_platform = None

CPLD_SYSFS_DIR = "/sys/bus/i2c/devices/0-0033"
I2C_DEV_ROOT = "/sys/bus/i2c/devices"
BOARD_ID_EVT = 3
PSU_VSENSE_110V = 0
PSU_VSENSE_220V = 1
VOLTAGE_110V_MIN = 90.0
VOLTAGE_110V_MAX = 132.0
VOLTAGE_220V_MIN = 180.0
VOLTAGE_220V_MAX = 264.0
VOLTAGE_110_SINGLE = 810
VOLTAGE_110_DUAL = 1810
VOLTAGE_220_SINGLE = 1410
VOLTAGE_220_DUAL = 2400
VSENSE_STABLE_POLLS = 3


class psu_monitor(object):
    def __init__(
        self,
        chassis=None,
        cpld_dir=CPLD_SYSFS_DIR,
        i2c_dev_root=I2C_DEV_ROOT,
        poetool_cmd="poetool",
        init_devices=True,
    ):
        self.cpld_dir = cpld_dir
        self.i2c_dev_root = i2c_dev_root
        self.poetool_cmd = poetool_cmd
        self.cand_vsense = None
        self.stable_cnt = 0
        self.evt_applied_vsense = None
        self.banks_synced_vsense = None

        if chassis is not None:
            self.pl = None
            self.cha = chassis
        else:
            self.pl = sonic_platform.platform.Platform()
            self.cha = self.pl.get_chassis()

        self.pre_sta = [True] * 2
        if init_devices:
            for i in range(0, 2):
                psu = self.cha.get_psu(i)
                self.pre_sta[i] = psu.get_presence()
                if not self.pre_sta[i]:
                    self.remove_device(i)

    def remove_device(self, index):
        psu = self.cha.get_psu(index)
        path = "/sys/bus/i2c/devices/i2c-3/delete_device"
        cmd = "echo 0x" + psu.i2c_addr + " > " + path
        driver_path = "/sys/bus/i2c/devices/3-00" + psu.i2c_addr
        if os.path.exists(driver_path):
            subprocess.getstatusoutput(cmd)
        cmd = "echo 0x" + str(int(psu.i2c_addr) - 8) + " > " + path
        driver_path = "/sys/bus/i2c/devices/3-00" + str(int(psu.i2c_addr) - 8)
        if os.path.exists(driver_path):
            subprocess.getstatusoutput(cmd)

    def probe_device(self, index):
        psu = self.cha.get_psu(index)
        path = "/sys/bus/i2c/devices/i2c-3/new_device"
        cmd = "echo pmbus 0x" + psu.i2c_addr + " > " + path
        driver_path = "/sys/bus/i2c/devices/3-00" + psu.i2c_addr
        if not os.path.exists(driver_path):
            subprocess.getstatusoutput(cmd)
        cmd = "echo wistron_eeprom 0x" + str(int(psu.i2c_addr) - 8) + " > " + path
        driver_path = "/sys/bus/i2c/devices/3-00" + str(int(psu.i2c_addr) - 8)
        if not os.path.exists(driver_path):
            subprocess.getstatusoutput(cmd)

    def update_psu(self):
        # fan status detect
        for i in range(0, 2):
            psu = self.cha.get_psu(i)
            pres = psu.get_presence()

            if pres and not self.pre_sta[i]:
                self.probe_device(i)
            elif not pres and self.pre_sta[i]:
                self.remove_device(i)

            self.pre_sta[i] = pres

    def _read_int(self, path):
        try:
            with open(path, "r") as f:
                return int(f.read().strip())
        except (OSError, ValueError):
            return None

    def _is_psu_input_active(self, index):
        idx = index + 1
        for suffix in ("present", "ac_ok", "power_good"):
            path = os.path.join(self.cpld_dir, "psu{}_{}".format(idx, suffix))
            if self._read_int(path) != 1:
                return False
        return True

    def _read_psu_vin(self, index):
        psu = self.cha.get_psu(index)
        if hasattr(psu, "get_voltage_vin"):
            try:
                vin = psu.get_voltage_vin()
                if vin is not None:
                    return float(vin)
            except (OSError, ValueError, TypeError):
                pass
        pattern = os.path.join(
            self.i2c_dev_root,
            "3-00{}".format(psu.i2c_addr),
            "hwmon",
            "hwmon*",
            "in1_input",
        )
        for path in sorted(glob.glob(pattern)):
            raw = self._read_int(path)
            if raw is not None:
                return float(raw) / 1000.0
        return None

    def _desired_vsense(self):
        vins = []
        for i in range(0, 2):
            if not self._is_psu_input_active(i):
                continue
            vin = self._read_psu_vin(i)
            if vin is None:
                continue
            if (VOLTAGE_110V_MIN <= vin <= VOLTAGE_110V_MAX) or (
                VOLTAGE_220V_MIN <= vin <= VOLTAGE_220V_MAX
            ):
                vins.append(vin)
        if not vins:
            return None, []
        target = (
            PSU_VSENSE_110V
            if min(vins) <= VOLTAGE_110V_MAX
            else PSU_VSENSE_220V
        )
        return target, vins

    def _apply_power_banks(self, board_id, target):
        if board_id == BOARD_ID_EVT:
            if target == PSU_VSENSE_110V:
                pairs = (
                    ("3", VOLTAGE_110_DUAL),
                    ("1", VOLTAGE_110_SINGLE),
                    ("2", VOLTAGE_110_SINGLE),
                )
            else:
                pairs = (
                    ("3", VOLTAGE_220_DUAL),
                    ("1", VOLTAGE_220_SINGLE),
                    ("2", VOLTAGE_220_SINGLE),
                )
        else:
            if target == PSU_VSENSE_110V:
                pairs = (("2", VOLTAGE_110_DUAL), ("0", VOLTAGE_110_SINGLE))
            else:
                pairs = (("3", VOLTAGE_220_DUAL), ("1", VOLTAGE_220_SINGLE))

        for bank, watts in pairs:
            cmd = [
                self.poetool_cmd,
                "mgmt",
                "set_power_banks",
                bank,
                str(watts),
                "570",
                "440",
                "0xa",
            ]
            try:
                proc = subprocess.run(
                    cmd,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=10,
                    check=False,
                )
                if proc.returncode != 0:
                    return False
            except (OSError, subprocess.SubprocessError):
                return False
        return True

    def update_vsense(self):
        board_id = self._read_int(os.path.join(self.cpld_dir, "board_id"))
        if board_id is None:
            self.cand_vsense = None
            self.stable_cnt = 0
            return

        target, vins = self._desired_vsense()
        if target is None:
            self.cand_vsense = None
            self.stable_cnt = 0
            return

        if board_id == BOARD_ID_EVT:
            cur = self.evt_applied_vsense
            needs_update = (cur != target)
        else:
            cur = self._read_int(os.path.join(self.cpld_dir, "psu_vsense"))
            if cur is None:
                self.cand_vsense = None
                self.stable_cnt = 0
                return
            needs_update = (cur != target) or (self.banks_synced_vsense != target)

        if not needs_update:
            self.cand_vsense = None
            self.stable_cnt = 0
            return

        if target == self.cand_vsense:
            self.stable_cnt += 1
        else:
            self.cand_vsense = target
            self.stable_cnt = 1

        if self.stable_cnt < VSENSE_STABLE_POLLS:
            return

        vin_desc = ",".join("{:.1f}V".format(v) for v in vins)
        banks_ok = self._apply_power_banks(board_id, target)
        if board_id == BOARD_ID_EVT:
            if banks_ok:
                self.evt_applied_vsense = target
                syslog.syslog(
                    syslog.LOG_NOTICE,
                    "psu_detect: updated EVT PoE power banks for vsense={} (vins={})".format(
                        target, vin_desc
                    ),
                )
        else:
            if banks_ok:
                self.banks_synced_vsense = target
            if cur != target:
                vsense_path = os.path.join(self.cpld_dir, "psu_vsense")
                try:
                    with open(vsense_path, "w") as f:
                        f.write("{}\n".format(target))
                    syslog.syslog(
                        syslog.LOG_NOTICE,
                        "psu_detect: updated psu_vsense {} -> {} (vins={}, banks_ok={})".format(
                            cur, target, vin_desc, banks_ok
                        ),
                    )
                except OSError as exc:
                    syslog.syslog(
                        syslog.LOG_ERR,
                        "psu_detect: failed writing {}: {}".format(vsense_path, exc),
                    )
            elif banks_ok:
                syslog.syslog(
                    syslog.LOG_NOTICE,
                    "psu_detect: synced PoE power banks for vsense={} (vins={})".format(
                        target, vin_desc
                    ),
                )

        self.cand_vsense = None
        self.stable_cnt = 0


def main():
    monitor = psu_monitor()

    # Loop forever:
    while True:
        time.sleep(1)
        monitor.update_psu()
        monitor.update_vsense()


if __name__ == '__main__':
    main()
