import importlib.util
import json
import os
import shutil
import subprocess
import unittest

PLUGIN_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SPEC = importlib.util.spec_from_file_location("buds_ctl", os.path.join(PLUGIN_DIR, "buds_ctl.py"))
buds_ctl = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(buds_ctl)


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
