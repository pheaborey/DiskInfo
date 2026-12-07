import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from cli import get_health_badge
from disk_info import (
    _collect_storage_cmdlets,
    _collect_wmi_fallback,
    _health_percentage,
    _health_status_label,
    _read_smartctl,
    _smart_health_for_device,
    _smartctl_health,
    _smart_temperature,
)


def build_smart_buffer(attributes):
    buffer = [0] * 512
    for index, (attribute_id, raw_value) in enumerate(attributes.items()):
        offset = 2 + index * 12
        buffer[offset] = attribute_id
        buffer[offset + 3] = 100
        buffer[offset + 4] = 100
        buffer[offset + 5:offset + 11] = raw_value.to_bytes(6, "little")
    return buffer


class HealthPercentageTests(unittest.TestCase):
    def test_uses_wear_data_when_available(self):
        self.assertEqual(_health_percentage(25, "Healthy"), 75)

    def test_clamps_wear_data_to_percentage_range(self):
        self.assertEqual(_health_percentage(120, "Healthy"), 0)

    def test_zero_wear_is_not_assumed_to_mean_perfect_health(self):
        self.assertIsNone(_health_percentage(0, "Healthy"))

    def test_reports_explicit_failures_as_zero(self):
        for status in ("Unhealthy", "Pred Fail", "Error"):
            with self.subTest(status=status):
                self.assertEqual(_health_percentage(None, status), 0)

    def test_only_status_scores_are_explicitly_estimated(self):
        self.assertIsNone(_health_percentage(None, "Healthy"))
        self.assertIsNone(_health_percentage(None, "OK"))
        self.assertEqual(_health_percentage(None, "Warning"), 50)
        self.assertEqual(_health_percentage(None, "Caution"), 50)
        self.assertEqual(_health_percentage(None, "Healthy", smart_verified=True), 100)

    def test_smart_sector_counts_produce_a_variable_condition_score(self):
        self.assertEqual(
            _health_percentage(
                None,
                "Caution",
                smart_verified=True,
                smart_attributes={5: {"raw16": 8}},
            ),
            52,
        )
        self.assertEqual(
            _health_percentage(
                None,
                "Caution",
                smart_attributes={
                    5: {"raw16": 8},
                    197: {"raw16": 1},
                    198: {"raw16": 1},
                },
            ),
            17,
        )

    def test_marks_status_only_health_as_unverified(self):
        self.assertEqual(_health_status_label("Healthy", None), "Unavailable")
        self.assertEqual(_health_status_label("Unhealthy", 0), "Unhealthy")

    def test_smart_reallocated_sectors_report_caution_without_fake_percentage(self):
        device_id = r"SCSI\DISK&VEN_UNITEK&PROD_\6&34311F27&1&000000"
        instance = device_id + "_0"

        result = _smart_health_for_device(
            device_id,
            [{"InstanceName": instance, "PredictFailure": False}],
            [{
                "InstanceName": instance,
                "VendorSpecific": build_smart_buffer({5: 7}),
            }],
        )

        self.assertEqual(result["status"], "Caution")
        self.assertIn("7 reallocated sectors", result["details"])

    def test_smart_failure_prediction_reports_unhealthy(self):
        device_id = r"SCSI\DISK&VEN_TEST&PROD_DISK\1&2&0"
        result = _smart_health_for_device(
            device_id,
            [{"InstanceName": device_id + "_0", "PredictFailure": True}],
            [],
        )

        self.assertEqual(result["status"], "Unhealthy")
        self.assertIn("predicts drive failure", result["details"])

    def test_reads_temperature_from_common_smart_attributes(self):
        attributes = _smart_health_for_device(
            r"SCSI\DISK&VEN_TEST&PROD_DISK\1&2&0",
            [],
            [{
                "InstanceName": r"SCSI\DISK&VEN_TEST&PROD_DISK\1&2&0_0",
                "VendorSpecific": build_smart_buffer({194: 37}),
            }],
        )["attributes"]

        self.assertEqual(_smart_temperature(attributes), 37)

    def test_smartctl_data_reports_health_wear_and_temperature(self):
        result = _smartctl_health({
            "smart_status": {"passed": True},
            "endurance_used": {"current_percent": 20},
            "temperature": {"current": 38},
            "model_name": "Example SSD",
            "ata_smart_attributes": {
                "table": [{
                    "id": 5,
                    "value": 100,
                    "worst": 100,
                    "raw": {"value": 0},
                }],
            },
        })

        self.assertEqual(result["health_pct"], 80)
        self.assertEqual(result["temperature"], 38)
        self.assertEqual(result["status"], "Healthy")
        self.assertEqual(result["model_name"], "Example SSD")

    def test_smartctl_reads_usb_hdd_temperature_and_reallocated_count(self):
        result = _smartctl_health({
            "smart_status": {"passed": True},
            "model_name": "FUJITSU MHY2080BH",
            "temperature": {"current": 41},
            "ata_smart_attributes": {
                "table": [{
                    "id": 5,
                    "value": 100,
                    "worst": 100,
                    "raw": {"value": 8555575377928},
                }],
            },
        })

        self.assertEqual(result["status"], "Caution")
        self.assertIn("8 reallocated sectors", result["details"])
        self.assertEqual(result["temperature"], 41)
        self.assertIsNone(result["health_pct"])
        self.assertEqual(result["model_name"], "FUJITSU MHY2080BH")

    def test_smartctl_reallocated_sectors_report_caution(self):
        result = _smartctl_health({
            "smart_status": {"passed": True},
            "ata_smart_attributes": {
                "table": [{
                    "id": 5,
                    "value": 100,
                    "worst": 100,
                    "raw": {"value": 7},
                }],
            },
        })

        self.assertEqual(result["status"], "Caution")
        self.assertIsNone(result["health_pct"])
        self.assertIn("7 reallocated sectors", result["details"])

    def test_smartctl_nvme_percentage_used_is_remaining_life(self):
        result = _smartctl_health({
            "nvme_smart_health_information_log": {
                "critical_warning": 0,
                "percentage_used": 65,
            },
        })

        self.assertEqual(result["status"], "Healthy")
        self.assertEqual(result["health_pct"], 35)

    @patch("disk_info._find_smartctl", return_value=r"C:\tools\smartctl.exe")
    @patch("disk_info.subprocess.run")
    def test_smartctl_uses_scan_discovered_usb_device_type(self, run, find_smartctl):
        run.side_effect = [
            SimpleNamespace(stdout=json.dumps({
                "devices": [
                    {"name": "/dev/sda", "type": "ata"},
                    {"name": "/dev/sdb", "type": "sat"},
                ],
            })),
            SimpleNamespace(stdout=json.dumps({
                "smart_status": {"passed": True},
                "temperature": {"current": 41},
            })),
        ]

        result = _read_smartctl("1")

        self.assertEqual(result["temperature"]["current"], 41)
        self.assertEqual(
            run.call_args_list[1].args[0],
            [
                r"C:\tools\smartctl.exe",
                "-j", "-a", "-d", "sat", "/dev/sdb",
            ],
        )


class CliHealthBadgeTests(unittest.TestCase):
    def test_caution_status_overrides_high_endurance_percentage(self):
        self.assertIn("90% (Caution)", get_health_badge(90, "Caution"))

    def test_failure_status_overrides_high_endurance_percentage(self):
        self.assertIn("Critical: Unhealthy", get_health_badge(90, "Unhealthy"))

    def test_very_low_sector_score_is_critical_even_with_caution_status(self):
        self.assertIn("0% (Critical)", get_health_badge(0, "Caution"))


class DiskCollectionHealthTests(unittest.TestCase):
    @patch("disk_info._run_powershell")
    @patch("disk_info._read_smartctl", return_value=None)
    def test_storage_status_alone_is_not_reported_as_100_percent(
        self, read_smartctl, run_powershell
    ):
        run_powershell.return_value = json.dumps({
            "P": [{"DeviceId": "0", "HealthStatusStr": "Healthy"}],
            "R": [],
            "T": [],
            "V": [],
        })

        disk = _collect_storage_cmdlets()[0]
        self.assertIsNone(disk["health_pct"])
        self.assertEqual(disk["health_status"], "Unavailable")
        self.assertIn("SMART data unavailable", disk["health_details"])

    @patch("disk_info._run_powershell")
    @patch("disk_info._read_smartctl", return_value=None)
    def test_storage_collection_uses_matched_smart_attributes(
        self, read_smartctl, run_powershell
    ):
        pnp_device_id = r"SCSI\DISK&VEN_UNITEK&PROD_\6&34311F27&1&000000"
        instance = pnp_device_id + "_0"
        run_powershell.return_value = json.dumps({
            "P": [{"DeviceId": "1", "HealthStatusStr": "Healthy"}],
            "R": [],
            "T": [],
            "V": [],
            "D": [{"Index": 1, "PNPDeviceID": pnp_device_id}],
            "S": [{"InstanceName": instance, "PredictFailure": False}],
            "A": [{
                "InstanceName": instance,
                "VendorSpecific": build_smart_buffer({5: 7}),
            }],
        })

        disk = _collect_storage_cmdlets()[0]
        self.assertEqual(disk["health_status"], "Caution")
        self.assertIn("7 reallocated sectors", disk["health_details"])
        self.assertIn("not reported life", disk["health_details"])
        self.assertEqual(disk["health_pct"], 58)
        self.assertEqual(disk["health_pct_source"], "SMART issue estimate")

    @patch("disk_info._run_powershell")
    @patch("disk_info._read_smartctl")
    def test_storage_collection_uses_usb_smartctl_telemetry(
        self, read_smartctl, run_powershell
    ):
        run_powershell.return_value = json.dumps({
            "P": [{
                "DeviceId": "1",
                "FriendlyName": "UNITEK",
                "Model": "UNITEK SCSI Disk Device",
                "HealthStatusStr": "Healthy",
            }],
            "R": [],
            "T": [],
            "V": [],
            "D": [],
            "S": [],
            "A": [],
        })
        read_smartctl.return_value = {
            "model_name": "FUJITSU MHY2080BH",
            "smart_status": {"passed": True},
            "temperature": {"current": 41},
            "ata_smart_attributes": {
                "table": [{
                    "id": 5,
                    "value": 100,
                    "worst": 100,
                    "raw": {"value": 8555575377928},
                }],
            },
        }

        disk = _collect_storage_cmdlets()[0]

        self.assertEqual(disk["model"], "FUJITSU MHY2080BH")
        self.assertEqual(disk["health_status"], "Caution")
        self.assertEqual(disk["health_pct"], 52)
        self.assertEqual(disk["health_pct_source"], "SMART issue estimate")
        self.assertIn("8 reallocated sectors", disk["health_details"])
        self.assertEqual(disk["temperature_display"], "41°C")

    @patch("disk_info._run_powershell")
    @patch("disk_info._read_smartctl", return_value=None)
    def test_storage_wear_and_temperature_are_reported(
        self, read_smartctl, run_powershell
    ):
        run_powershell.return_value = json.dumps({
            "P": [{"DeviceId": "0", "HealthStatusStr": "Healthy"}],
            "R": [{
                "DeviceId": "0",
                "Wear": 50,
                "Temperature": 38,
            }],
            "T": [],
            "V": [],
        })

        disk = _collect_storage_cmdlets()[0]
        self.assertEqual(disk["health_pct"], 50)
        self.assertEqual(disk["temperature"], 38)
        self.assertEqual(disk["temperature_display"], "38°C")

    @patch("disk_info._run_powershell")
    @patch("disk_info._read_smartctl", return_value=None)
    def test_wmi_collection_uses_smart_temperature(self, read_smartctl, run_powershell):
        pnp_device_id = r"SCSI\DISK&VEN_TEST&PROD_DISK\1&2&0"
        run_powershell.return_value = json.dumps({
            "D": [{
                "Index": 0,
                "Model": "Test HDD",
                "Status": "OK",
                "PNPDeviceID": pnp_device_id,
            }],
            "V": [],
            "S": [],
            "A": [{
                "InstanceName": pnp_device_id + "_0",
                "VendorSpecific": build_smart_buffer({194: 36}),
            }],
        })

        disk = _collect_wmi_fallback()[0]
        self.assertEqual(disk["temperature"], 36)
        self.assertEqual(disk["temperature_display"], "36°C")

    @patch("disk_info._run_powershell")
    @patch("disk_info._read_smartctl")
    def test_wmi_collection_uses_smartctl_temperature(
        self, read_smartctl, run_powershell
    ):
        run_powershell.return_value = json.dumps({
            "D": [{
                "Index": 0,
                "Model": "USB HDD",
                "Status": "OK",
                "PNPDeviceID": r"USBSTOR\DISK&VEN_TEST",
            }],
            "V": [],
            "S": [],
            "A": [],
        })
        read_smartctl.return_value = {
            "smart_status": {"passed": True},
            "temperature": {"current": 42},
        }

        disk = _collect_wmi_fallback()[0]
        self.assertEqual(disk["temperature"], 42)
        self.assertEqual(disk["temperature_display"], "42°C")
        self.assertEqual(disk["health_pct"], 100)
        self.assertEqual(disk["health_pct_source"], "Status-derived estimate")

    @patch("disk_info._run_powershell")
    @patch("disk_info._read_smartctl", return_value=None)
    def test_storage_unhealthy_status_is_reported_as_zero(
        self, read_smartctl, run_powershell
    ):
        run_powershell.return_value = json.dumps({
            "P": [{"DeviceId": "0", "HealthStatusStr": "Unhealthy"}],
            "R": [],
            "T": [],
            "V": [],
        })

        self.assertEqual(_collect_storage_cmdlets()[0]["health_pct"], 0)

    @patch("disk_info._run_powershell")
    @patch("disk_info._read_smartctl", return_value=None)
    def test_wmi_predicted_failure_is_reported_as_zero(
        self, read_smartctl, run_powershell
    ):
        run_powershell.return_value = json.dumps({
            "D": [{"Index": 0, "Status": "Pred Fail"}],
            "V": [],
        })

        self.assertEqual(_collect_wmi_fallback()[0]["health_pct"], 0)


if __name__ == "__main__":
    unittest.main()
