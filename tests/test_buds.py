import importlib.util
import json
import os
import shutil
import socket
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

PLUGIN_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SPEC = importlib.util.spec_from_file_location("buds_ctl", os.path.join(PLUGIN_DIR, "buds_ctl.py"))
buds_ctl = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(buds_ctl)


class BudsDaemonLifecycleTests(unittest.TestCase):
    def test_exits_after_last_client_disconnects_and_allows_reconnect(self):
        with tempfile.TemporaryDirectory() as runtime_dir:
            socket_path = os.path.join(runtime_dir, "buds.sock")
            with (
                patch.object(buds_ctl, "SOCK_PATH", socket_path),
                patch.object(buds_ctl.Gio, "bus_get_sync"),
            ):
                daemon = buds_ctl.BudsDaemon()
                context = buds_ctl.GLib.MainContext.default()

                def exercise_clients():
                    self.assertIsNotNone(getattr(daemon, "idle_timer_id", None))
                    for _ in range(2):
                        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
                            client.connect(socket_path)
                            context.iteration(False)
                            self.assertEqual(len(daemon.clients), 1)
                            self.assertIsNone(daemon.idle_timer_id)
                        context.iteration(False)
                        self.assertEqual(daemon.clients, [])
                        self.assertIsNotNone(daemon.idle_timer_id)
                        self.assertTrue(os.path.exists(socket_path))

                    timer = context.find_source_by_id(daemon.idle_timer_id)
                    timer.set_ready_time(0)
                    context.iteration(False)

                with (
                    patch.object(daemon, "_discover_bluez_device"),
                    patch.object(daemon, "_subscribe_bluez"),
                    patch.object(daemon.loop, "run", side_effect=exercise_clients),
                    patch.object(daemon.loop, "quit") as quit_loop,
                ):
                    daemon.run()

                quit_loop.assert_called_once_with()
                self.assertFalse(os.path.exists(socket_path))


class BudsDeviceSelectionTests(unittest.TestCase):
    def test_selects_only_paired_devices_and_rechecks_before_connect(self):
        paired = "/org/bluez/hci0/dev_paired"
        unpaired = "/org/bluez/hci0/dev_unpaired"
        devices = {
            unpaired: {"org.bluez.Device1": {
                "Name": "realme Buds Air 5", "Connected": True, "Paired": False,
            }},
            paired: {"org.bluez.Device1": {
                "Name": "realme Buds Air 5", "Connected": False, "Paired": True,
            }},
        }
        bus = Mock()
        bus.call_sync.return_value.unpack.return_value = (devices,)
        with patch.object(buds_ctl.Gio, "bus_get_sync", return_value=bus):
            daemon = buds_ctl.BudsDaemon()

        daemon._discover_bluez_device()
        self.assertEqual(daemon.device_path, paired)
        self.assertTrue(daemon._call_bluez_device("Connect")[0])
        self.assertEqual(bus.call.call_args.args[1], paired)

        bus.call.reset_mock()
        devices[paired]["org.bluez.Device1"]["Paired"] = False
        self.assertFalse(daemon._call_bluez_device("Connect")[0])
        self.assertIsNone(daemon.device_path)
        self.assertFalse(daemon.state["found"])
        bus.call.assert_not_called()


class BudsProtocolTests(unittest.TestCase):
    def test_leb128_roundtrip(self):
        for val in (0, 7, 127, 128, 255, 16384):
            enc = buds_ctl.encode_leb128(val)
            dec = buds_ctl.decode_leb128(enc, 0)
            self.assertEqual(dec, (val, len(enc)))

    def test_build_frame_and_battery_parse(self):
        frame = buds_ctl.build_frame(0x0106, 0xF0)
        self.assertEqual(frame, bytes.fromhex("aa0700000601f00000"))

        d = buds_ctl.BudsDaemon.__new__(buds_ctl.BudsDaemon)
        d.state = d._empty_state()
        d.tx_queue = []
        d.rfcomm_sock = None

        # Battery reply: Left 90% not charging, Right 80% charging (0x80 | 80 = 0xD0), Case 0 (lid closed)
        changed = d._handle_frame(0x8106, 0xF0, bytes([0x00, 0x03, 0x01, 0x5A, 0x02, 0xD0, 0x03, 0x00]))
        self.assertTrue(changed)
        self.assertEqual(d.state["left"]["battery"], 90)
        self.assertFalse(d.state["left"]["charging"])
        self.assertEqual(d.state["right"]["battery"], 80)
        self.assertTrue(d.state["right"]["charging"])
        self.assertIsNone(d.state["case"]["battery"])

    def test_anc_and_bass_parse(self):
        d = buds_ctl.BudsDaemon.__new__(buds_ctl.BudsDaemon)
        d.state = d._empty_state()
        d.tx_queue = []
        d.rfcomm_sock = None

        # ANC push 0x03: Deep (0x08)
        self.assertTrue(d._handle_frame(0x0204, 0xFF, bytes([0x03, 0x01, 0x01, 0x08])))
        self.assertEqual(d.state["ancMode"], "anc_deep")
        self.assertEqual(d.state["lastAncSubmode"], "anc_deep")

        # BassWave level -3 (0xFD)
        self.assertTrue(d._handle_frame(0x8124, 0x01, bytes([0x00, 0xFB, 0x05, 0xFD])))
        self.assertEqual(d.state["bassLevel"], -3)

    def test_wear_decoding(self):
        self.assertEqual(buds_ctl.decode_wear_state(0x03), "in_ear")
        self.assertEqual(buds_ctl.decode_wear_state(0x07), "in_ear")
        self.assertEqual(buds_ctl.decode_wear_state(0x01), "out_of_ear")
        self.assertEqual(buds_ctl.decode_wear_state(0x04), "in_case_open")
        self.assertEqual(buds_ctl.decode_wear_state(0x00), "in_case")

    def test_model_js_sanitization_and_formatting(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node not installed")
        model_js_path = os.path.join(PLUGIN_DIR, "Model.js")
        with open(model_js_path, "r", encoding="utf-8") as fh:
            src = fh.read().replace(".pragma library", "")
        script = src + """
const state = parseStateLine(JSON.stringify({
  found: true,
  name: '<img src="https://example.invalid/tracker">realme\\nBuds',
  connected: true,
  rfcommReady: true,
  left: { battery: 90, charging: false, wear: 'in_ear' },
  right: { battery: 80, charging: true, wear: 'in_ear' },
  case: { battery: null, charging: false, lidOpen: false },
  ancMode: 'anc_deep',
  error: '<script>alert(1)</script>bad'
}));
const tip = formatTooltip(state, 'ANC · Deep');
const label = formatBarLabel(state, true);
console.log(JSON.stringify({ name: state.name, error: state.error, tip, label }));
"""
        out = subprocess.check_output([node, "-e", script], text=True)
        res = json.loads(out)
        self.assertNotIn("<", res["name"])
        self.assertNotIn(">", res["name"])
        self.assertNotIn("<", res["tip"])
        self.assertNotIn("<", res["error"])
        self.assertEqual(res["label"], "L90 R80%")


if __name__ == "__main__":
    unittest.main()
