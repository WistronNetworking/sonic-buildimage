"""Thermal shutdown regressions with mocked hardware; standard library only."""

import ast
import math
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import types
import unittest
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
PLATFORMS = ROOT / "platform/marvell-prestera/sonic-platform-wistron"
SKU = PLATFORMS / "es1227_36ts_p"


def load_classes(path, names, **namespace):
    """Execute the actual class bodies without importing hardware bindings."""
    nodes = [node for node in ast.parse(path.read_text()).body
             if isinstance(node, ast.ClassDef) and node.name in names]
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(path), "exec"), namespace)
    return namespace


class MacTemperatureTests(unittest.TestCase):
    def test_mac_temperature_uses_maximum_then_average(self):
        platforms = {
            "es1227_36ts_p": 3,
            "es1227_54ts": 7,
            "es1227_54ts_p2": 8,
            "es2227_54ts": 7,
            "es2227_54ts_p": 8,
        }
        cases = (
            ("55.125", "49.5", 55.125, False),
            (None, "49.5", 49.5, True),
            ("0", "49.5", 49.5, True),
            (None, None, 0.0, True),
            ("0", None, 0.0, True),
        )
        for sku, index in platforms.items():
            path = PLATFORMS / sku / "sonic_platform/thermal.py"
            thermal = load_classes(path, ["Thermal"], ThermalBase=object, Fan=mock.Mock())["Thermal"](index)
            for maximum, average, expected, reads_average in cases:
                with self.subTest(sku=sku, maximum=maximum, average=average):
                    values = {"maximum_temperature": maximum, "average_temperature": average}
                    database = mock.Mock()
                    database.hget.side_effect = lambda table, field: values[field]
                    connector = mock.Mock(return_value=database)
                    swsscommon = types.ModuleType("swsscommon")
                    swsscommon.__path__ = []
                    swsscommon_module = types.ModuleType("swsscommon.swsscommon")
                    swsscommon_module.DBConnector = connector
                    with mock.patch.dict("sys.modules", {
                        "swsscommon": swsscommon,
                        "swsscommon.swsscommon": swsscommon_module,
                    }):
                        self.assertEqual(thermal.get_temperature(), expected)
                    connector.assert_called_once_with("STATE_DB", 0, True, "")
                    calls = [mock.call("ASIC_TEMPERATURE_INFO", "maximum_temperature")]
                    if reads_average:
                        calls.append(mock.call("ASIC_TEMPERATURE_INFO", "average_temperature"))
                    self.assertEqual(database.hget.call_args_list, calls)


class ThermalTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="wistron-thermal-test-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.log = mock.Mock()
        self.info_ns = load_classes(SKU / "sonic_platform/thermal_infos.py", ["ThermalInfo", "ChassisInfo"],
                                   math=math, ThermalPolicyInfoBase=object, thermal_json_object=lambda name: lambda cls: cls)
        thermal_ns = load_classes(SKU / "sonic_platform/thermal.py", ["Thermal"], ThermalBase=object)
        self.sensor = thermal_ns["Thermal"](0)
        self.sensor.get_presence = mock.Mock(return_value=True)
        self.sensor.get_temperature = mock.Mock(return_value=40.0)
        self.chassis = mock.Mock()
        self.chassis.get_num_thermals.return_value = 1
        self.chassis.get_thermal.return_value = self.sensor
        self.info = self.info_ns["ThermalInfo"]()

    def sample(self, temp):
        self.sensor.get_temperature.return_value = temp
        self.info.collect(self.chassis)

    def test_uses_existing_high_and_critical_thresholds(self):
        self.assertFalse(hasattr(self.sensor, "get_caution2_threshold"))
        self.sample(40)
        self.assertFalse(self.info.is_over_high_threshold())
        self.sample(90)
        self.assertTrue(self.info.is_over_high_threshold())
        self.assertFalse(self.info.is_over_high_critical_threshold())
        self.sample(95)
        self.assertTrue(self.info.is_over_high_critical_threshold())
        self.assertEqual(self.info.get_shutdown_temp_dict(), {"CPU Temp": 95.0})

    def test_persistent_high_temperature_and_recovery(self):
        self.sample(91)
        self.assertFalse(self.info.is_warm_up_and_over_high_threshold())
        self.sample(91)
        self.assertTrue(self.info.is_warm_up_and_over_high_threshold())
        self.sample(40)
        self.assertFalse(self.info.is_warm_up_and_over_high_threshold())
        self.assertEqual(self.info.get_shutdown_temp_dict(), {})
        self.sample(91)
        self.assertFalse(self.info.is_warm_up_and_over_high_threshold())

    def test_missing_or_invalid_sensor_does_not_retain_alarm(self):
        for value in (None, float("nan"), float("inf"), "N/A"):
            with self.subTest(value=value):
                self.sample(95)
                self.sample(value)
                self.assertFalse(self.info.is_over_high_critical_threshold())
                self.assertEqual(self.info.get_shutdown_temp_dict(), {})
        self.sample(95)
        self.sensor.get_presence.return_value = False
        self.info.collect(self.chassis)
        self.assertEqual(self.info.get_temp_dict(), {})

    def action(self):
        infos = types.ModuleType("review_platform.thermal_infos")
        infos.ThermalInfo = self.info_ns["ThermalInfo"]
        infos.ChassisInfo = self.info_ns["ChassisInfo"]
        constants = types.ModuleType("sonic_platform.chassis")
        constants.HOST_REBOOT_CAUSE_PATH = str(self.root / "host") + "/"
        constants.PMON_REBOOT_CAUSE_PATH = str(self.root / "pmon") + "/"
        constants.REBOOT_CAUSE_FILE = "reboot-cause.txt"
        patcher = mock.patch.dict("sys.modules", {"review_platform.thermal_infos": infos, "sonic_platform.chassis": constants})
        patcher.start()
        self.addCleanup(patcher.stop)
        namespace = load_classes(SKU / "sonic_platform/thermal_actions.py", ["SetFanSpeedAction", "SwitchPolicyAction"],
                                 __name__="review_platform.thermal_actions", __package__="review_platform", os=os,
                                 ThermalPolicyActionBase=object, thermal_json_object=lambda name: lambda cls: cls,
                                 sonic_logger=self.log, sonic_platform=mock.Mock())
        info = infos.ChassisInfo()
        info.collect(self.chassis)
        return namespace["SwitchPolicyAction"](), {"thermal_info": self.info, "chassis_info": info}

    def test_shutdown_records_cause_before_cpld_write_without_shell_commands(self):
        self.sample(95)
        action, data = self.action()
        order = []
        def power_down():
            self.assertEqual((self.root / "host/reboot-cause.txt").read_text(), "Thermal - CPU\n")
            self.assertEqual(order, ["sync"])
            return True
        self.chassis.power_down.side_effect = power_down
        with mock.patch("os.sync", side_effect=lambda: order.append("sync")), mock.patch("os.system") as shell:
            self.assertTrue(action.execute(data))
        shell.assert_not_called()

    def test_shutdown_failure_is_reported_and_retryable(self):
        self.sample(95)
        action, data = self.action()
        self.chassis.power_down.side_effect = [False, OSError("CPLD not ready"), True]
        with mock.patch("os.sync"), mock.patch("os.system") as shell:
            self.assertFalse(action.execute(data))
            self.assertFalse(action.execute(data))
            self.assertTrue(action.execute(data))
        shell.assert_not_called()
        self.log.log_error.assert_called()

    def test_normal_temperature_never_requests_shutdown(self):
        self.sample(40)
        action, data = self.action()
        with mock.patch("os.sync") as sync:
            action.execute(data)
        self.chassis.power_down.assert_not_called()
        sync.assert_not_called()

    def test_cause_write_failure_does_not_block_hardware_shutdown(self):
        self.sample(95)
        action, data = self.action()
        self.chassis.power_down.return_value = True
        with mock.patch("os.makedirs", side_effect=PermissionError("read-only")), mock.patch("os.sync"):
            self.assertTrue(action.execute(data))
        self.log.log_error.assert_called()

    def test_chassis_reports_sysfs_write_failure(self):
        namespace = load_classes(SKU / "sonic_platform/chassis.py", ["Chassis"],
                                 ChassisBase=object, CPLD_SYSFS_DIR=str(self.root), sonic_logger=self.log)
        chassis = namespace["Chassis"].__new__(namespace["Chassis"])
        self.assertTrue(chassis.power_down())
        self.assertEqual((self.root / "system_power_down").read_text(), "0")
        with mock.patch("builtins.open", side_effect=OSError("I2C write failed")):
            self.assertFalse(chassis.power_down())

    @unittest.skipUnless(shutil.which("cc"), "C compiler unavailable")
    def test_driver_returns_i2c_errors_to_sysfs_caller(self):
        source = (SKU / "modules/wistron_cpld.c").read_text()
        start = source.index("static ssize_t power_down_write(")
        function = source[start:source.index("\n}\n", start) + 3]
        harness = '''
#include <assert.h>
#include <errno.h>
#include <stdlib.h>
#include <sys/types.h>
struct device { int unused; };
struct device_attribute { int unused; };
struct i2c_client { int unused; };
static int list_lock, locked, read_result, write_result;
#define CPLD_SYS_POWER_DOWN_REG 1
static struct i2c_client *to_i2c_client(struct device *dev) { return (void *)dev; }
static int kstrtoint(const char *s, int base, int *value) { *value = atoi(s); return 0; }
static void mutex_lock(int *lock) { locked++; }
static void mutex_unlock(int *lock) { locked--; }
static int i2c_smbus_read_byte_data(struct i2c_client *c, int reg) { return read_result; }
static int i2c_smbus_write_byte_data(struct i2c_client *c, int reg, int value) { return write_result; }
'''
        harness += function + '''
int main(void) {
    struct device dev = {0};
    write_result = -EIO;
    assert(power_down_write(&dev, 0, "0", 1) == -EIO);
    assert(locked == 0);
    read_result = -ENXIO;
    assert(power_down_write(&dev, 0, "0", 1) == -ENXIO);
    assert(locked == 0);
    read_result = 1; write_result = 0;
    assert(power_down_write(&dev, 0, "0", 1) == 1);
    assert(locked == 0);
    assert(power_down_write(&dev, 0, "2", 1) == -EINVAL);
    return 0;
}
'''
        path = self.root / "power_down.c"
        path.write_text(harness)
        subprocess.run(["cc", "-o", str(self.root / "power_down"), str(path)], check=True)
        subprocess.run([str(self.root / "power_down")], check=True)


FAN_CURVE_SKUS = {
    # Sensor names in chassis index order, exhaust airflow.
    "es1227_54ts": ["XFMR Ambient", "DDR Ambient", "System Ambient", "PSU 1 Temp", "PSU 2 Temp",
                    "CPU Temp", "Dimm Temp", "MAC Temp"] + ["XCVR %d Temp" % i for i in range(1, 7)],
    "es1227_54ts_p2": ["XFMR Ambient", "DDR Ambient", "System Ambient", "PSU 1 Temp", "PSU 2 Temp",
                       "CPU Temp", "Dimm Temp", "PoE Temp", "MAC Temp"] + ["XCVR %d Temp" % i for i in range(1, 7)],
    "es2227_54ts": ["XFMR Ambient", "DDR Ambient", "System Ambient", "PSU 1 Temp", "PSU 2 Temp",
                    "CPU Temp", "Dimm Temp", "MAC Temp"] + ["XCVR %d Temp" % i for i in range(1, 7)],
    "es2227_54ts_p": ["XFMR Ambient", "DDR Ambient", "System Ambient", "PSU 1 Temp", "PSU 2 Temp",
                      "CPU Temp", "Dimm Temp", "PoE Temp", "MAC Temp"] + ["XCVR %d Temp" % i for i in range(1, 7)],
}


def load_constants(path, names, namespace):
    """Execute the module-level assignments that the class bodies read."""
    nodes = [node for node in ast.parse(path.read_text()).body
             if isinstance(node, ast.Assign)
             and any(isinstance(target, ast.Name) and target.id in names for target in node.targets)]
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(path), "exec"), namespace)
    return namespace


class FanCurveSensor:
    def __init__(self, name):
        self.name, self.temp, self.present = name, 30.0, not name.startswith("XCVR")

    def get_presence(self): return self.present
    def get_name(self): return self.name
    def get_temperature(self): return self.temp
    def get_high_threshold(self): return 200.0
    def get_caution2_threshold(self): return 210.0
    def get_high_critical_threshold(self): return 220.0

class FanCurveTests(unittest.TestCase):
    """fan.set_speed must not depend on which sensors are present."""

    def load(self, sku):
        self.sensors = [FanCurveSensor(name) for name in FAN_CURVE_SKUS[sku]]
        self.speeds = []
        fan = mock.Mock()
        fan.get_presence.return_value = True
        fan.get_status.return_value = True
        fan.get_direction.return_value = "exhaust"
        fan.set_speed.side_effect = lambda speed: self.speeds.append(speed) or True
        self.chassis = mock.Mock()
        self.chassis.get_num_thermals.return_value = len(self.sensors)
        self.chassis.get_thermal.side_effect = lambda index: self.sensors[index]
        self.chassis.get_all_fans.return_value = [fan]
        self.chassis.get_fan.return_value = fan
        path = PLATFORMS / sku / "sonic_platform"
        info_ns = load_classes(path / "thermal_infos.py", ["FanInfo", "ThermalInfo"], math=math,
                               ThermalPolicyInfoBase=object, thermal_json_object=lambda name: lambda cls: cls)
        infos = types.ModuleType("review_platform.thermal_infos")
        infos.FanInfo, infos.ThermalInfo = info_ns["FanInfo"], info_ns["ThermalInfo"]
        patcher = mock.patch.dict("sys.modules", {"review_platform.thermal_infos": infos})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.log = mock.Mock()
        platform = mock.Mock()
        platform.platform.Platform.return_value.get_chassis.return_value = self.chassis
        namespace = load_constants(path / "thermal_actions.py",
                                   ["SENSORS_NUM", "SENSOR_INDEX", "COFF_KA", "COFF_KB"], {})
        # fan.set_speed reuses the class name of fan.all.set_speed and is defined later, so it wins.
        namespace = load_classes(path / "thermal_actions.py", ["SetFanSpeedAction", "SetAllFanSpeedAction"],
                                 __name__="review_platform.thermal_actions", __package__="review_platform",
                                 ThermalPolicyActionBase=object, thermal_json_object=lambda name: lambda cls: cls,
                                 sonic_logger=self.log, sonic_platform=platform, **namespace)
        self.action = namespace["SetAllFanSpeedAction"]()
        self.info, self.fan_info = info_ns["ThermalInfo"](), info_ns["FanInfo"]()

    def sensor(self, name):
        return next(sensor for sensor in self.sensors if sensor.name == name)

    def run_curve(self):
        self.speeds.clear()
        self.info.collect(self.chassis)
        self.fan_info.collect(self.chassis)
        self.action.execute({"thermal_info": self.info, "fan_info": self.fan_info})
        return self.speeds

    def test_one_psu_keeps_fan_curve_running(self):
        for sku in FAN_CURVE_SKUS:
            with self.subTest(sku=sku):
                self.load(sku)
                self.sensor("PSU 2 Temp").present = False
                self.assertEqual(self.run_curve(), [30])
                self.log.log_warning.assert_not_called()

    def test_fan_curve_reads_mac_when_an_optic_is_inserted(self):
        for sku in FAN_CURVE_SKUS:
            with self.subTest(sku=sku):
                self.load(sku)
                self.sensor("PSU 2 Temp").present = False
                self.sensor("XCVR 1 Temp").present = True
                self.sensor("MAC Temp").temp = 100.0
                self.assertEqual(self.run_curve(), [100])

    def test_missing_curve_sensor_runs_fans_at_full_speed_and_logs_once(self):
        for sku in FAN_CURVE_SKUS:
            with self.subTest(sku=sku):
                self.load(sku)
                self.sensor("CPU Temp").present = False
                self.assertEqual(self.run_curve(), [100])
                self.assertEqual(self.run_curve(), [100])
                self.assertEqual(self.log.log_warning.call_count, 1)
                self.assertIn("CPU Temp", self.log.log_warning.call_args[0][0])
                self.sensor("CPU Temp").present = True
                self.assertEqual(self.run_curve(), [30])
                self.assertEqual(self.log.log_notice.call_count, 1)


class PoeTemperatureTests(unittest.TestCase):
    def test_empty_or_invalid_poe_temp_reads_zero(self):
        for sku in ("es1227_54ts_p2", "es2227_54ts_p"):
            path = PLATFORMS / sku / "sonic_platform/thermal.py"
            thermal = load_classes(path, ["Thermal"], ThermalBase=object, Fan=mock.Mock())["Thermal"](7)
            for raw, expected in (("", 0.0), ("not-a-number", 0.0), ("45", 45.0)):
                with self.subTest(sku=sku, raw=raw):
                    with mock.patch.object(thermal, "_Thermal__read_txt_file", return_value=raw):
                        self.assertEqual(thermal.get_temperature(), expected)


if __name__ == "__main__":
    unittest.main()
