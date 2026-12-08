#!/usr/bin/env python3
"""
Single-instance RFCOMM bridge & CLI for realme Buds Air 5 (OPOv1 protocol).

Modes:
  buds_ctl.py --daemon           Run single-instance Unix-socket daemon (auto-launched).
  buds_ctl.py --stream           Stream newline-delimited JSON state updates to stdout.
  buds_ctl.py state              Print current JSON state once and exit.
  buds_ctl.py cmd <action> ...   Send a control command to the daemon.
"""

import argparse
import errno
import fcntl
import json
import os
import socket
import struct
import subprocess
import sys
import time

import gi

gi.require_version("Gio", "2.0")
from gi.repository import Gio, GLib

OPO_UUID = "0000079a-d102-11e1-9b23-00025b00a5a5"
SPP_UUID = "00001101-0000-1000-8000-00805f9b34fb"
RFCOMM_CHANNELS = (15, 12)

RUNTIME_DIR = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
SOCK_PATH = os.path.join(RUNTIME_DIR, "realme-buds.sock")
LOCK_PATH = os.path.join(RUNTIME_DIR, "realme-buds.lock")
IDLE_SHUTDOWN_SECONDS = 5
WEAR_FRESHNESS_SECONDS = 5
FIND_COMMAND = 0x0400
EARBUDS = ("left", "right")

ANC_NAME_TO_MASK = {
    "off": 0x01,
    "transparency": 0x02,
    "anc_light": 0x04,
    "anc_deep": 0x08,
    "anc_medium": 0x10,
    "anc_smart": 0x20,
}
ANC_MASK_TO_NAME = {v: k for k, v in ANC_NAME_TO_MASK.items()}

FEATURE_NAME_TO_ID = {
    "wear_detection": 0x04,
    "game_mode": 0x06,
    "vocal_enhance": 0x09,
    "dual_connection": 0x11,
    "wind_reduction": 0x1A,
    "bass_wave": 0x1D,
}
FEATURE_ID_TO_NAME = {v: k for k, v in FEATURE_NAME_TO_ID.items()}

CODEC_NAMES = {
    1: "SBC",
    2: "AAC",
    3: "LDAC",
    4: "aptX",
    5: "aptX HD",
    6: "aptX Adaptive",
    7: "LHDC",
    8: "LHDC V5",
}


def encode_leb128(n: int) -> bytes:
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def decode_leb128(buf: bytes | bytearray, offset: int) -> tuple[int, int] | None:
    val = 0
    shift = 0
    idx = offset
    while idx < len(buf) and idx - offset < 3:
        b = buf[idx]
        val |= (b & 0x7F) << shift
        idx += 1
        if not (b & 0x80):
            return val, idx - offset
        shift += 7
    if idx - offset >= 3:
        return -1, 1
    return None


def build_frame(cmd: int, seq: int, payload: bytes = b"") -> bytes:
    total_len = 7 + len(payload)
    return (
        b"\xaa"
        + encode_leb128(total_len)
        + b"\x00\x00"
        + struct.pack("<HBH", cmd, seq, len(payload))
        + payload
    )


def decode_wear_state(state: int) -> str:
    # Clear safe-remind bit 3
    s = state & ~0x08
    if s in (3, 7):
        return "in_ear"
    if s in (1, 5):
        return "out_of_ear"
    if s == 4:
        return "in_case_open"
    if s == 0:
        return "in_case"
    return "unknown"


class BudsDaemon:
    def __init__(self) -> None:
        self.bus = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
        self.loop = GLib.MainLoop()

        self.clients: list[socket.socket] = []
        self.client_watches: dict[int, int] = {}
        self.server_sock: socket.socket | None = None
        self.server_watch: int | None = None
        self.idle_timer_id: int | None = None

        self.rfcomm_sock: socket.socket | None = None
        self.rfcomm_watch: int | None = None
        self.rx_buf = bytearray()
        self.tx_queue: list[tuple[int, int, bytes]] = []
        self.tx_timer_id: int | None = None
        self.poll_timer_id: int | None = None
        self.reconnect_timer_id: int | None = None
        self.seq_counter = 1
        self.connect_attempt = 0

        self.device_path: str | None = None
        self.state = self._empty_state()
        self.wear_received_at: dict[str, float] = {}

    def _empty_state(self) -> dict:
        return {
            "found": False,
            "address": "",
            "name": "realme Buds Air 5",
            "connected": False,
            "rfcommReady": False,
            "bluezBattery": None,
            "firmware": "",
            "codec": "",
            "left": {"battery": None, "charging": False, "wear": "unknown"},
            "right": {"battery": None, "charging": False, "wear": "unknown"},
            "case": {"battery": None, "charging": False, "lidOpen": False},
            "ancMode": "off",
            "lastAncSubmode": "anc_deep",
            "holdMask": 0x0B,
            "eqPreset": 0,
            "bassLevel": 0,
            "features": {
                "wear_detection": False,
                "game_mode": False,
                "vocal_enhance": False,
                "dual_connection": False,
                "wind_reduction": False,
                "bass_wave": False,
            },
            "finding": False,
            "error": "",
            "batteryHealthSupported": False,
            "updatedAt": int(time.time()),
        }

    def _next_seq(self) -> int:
        s = self.seq_counter
        self.seq_counter = 1 if self.seq_counter >= 0xBF else self.seq_counter + 1
        return s

    def _broadcast(self) -> None:
        self.state["updatedAt"] = int(time.time())
        line = (json.dumps(self.state, separators=(",", ":")) + "\n").encode("utf-8")
        dead: list[socket.socket] = []
        for c in list(self.clients):
            try:
                c.sendall(line)
            except OSError:
                dead.append(c)
        for c in dead:
            self._remove_client(c)

    def _remove_client(self, c: socket.socket) -> None:
        fd = c.fileno()
        wid = self.client_watches.pop(fd, None)
        if wid is not None:
            GLib.source_remove(wid)
        if c in self.clients:
            self.clients.remove(c)
        try:
            c.close()
        except OSError:
            pass
        self._schedule_idle_shutdown()

    def _schedule_idle_shutdown(self) -> None:
        if not self.clients and self.idle_timer_id is None:
            self.idle_timer_id = GLib.timeout_add_seconds(
                IDLE_SHUTDOWN_SECONDS, self._exit_if_idle, priority=GLib.PRIORITY_DEFAULT_IDLE
            )

    def _cancel_idle_shutdown(self) -> None:
        if self.idle_timer_id is not None:
            GLib.source_remove(self.idle_timer_id)
            self.idle_timer_id = None

    def _exit_if_idle(self) -> bool:
        self.idle_timer_id = None
        if not self.clients:
            self.loop.quit()
        return False

    def _setup_unix_server(self) -> None:
        if os.path.exists(SOCK_PATH):
            try:
                os.unlink(SOCK_PATH)
            except OSError:
                pass
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            srv.setblocking(False)
            srv.bind(SOCK_PATH)
        except OSError:
            srv.close()
            raise
        self.server_sock = srv
        os.chmod(SOCK_PATH, 0o600)
        srv.listen(16)
        self.server_watch = GLib.io_add_watch(
            srv.fileno(), GLib.PRIORITY_DEFAULT, GLib.IO_IN, self._on_unix_accept
        )

    def _close_unix_server(self) -> None:
        for client in list(self.clients):
            self._remove_client(client)
        self._cancel_idle_shutdown()
        if self.server_watch is not None:
            GLib.source_remove(self.server_watch)
            self.server_watch = None
        if self.server_sock is not None:
            self.server_sock.close()
            self.server_sock = None
            try:
                os.unlink(SOCK_PATH)
            except FileNotFoundError:
                pass

    def _on_unix_accept(self, _fd: int, _cond: GLib.IOCondition) -> bool:
        assert self.server_sock is not None
        while True:
            try:
                conn, _ = self.server_sock.accept()
            except BlockingIOError:
                break
            self._cancel_idle_shutdown()
            conn.setblocking(False)
            wid = GLib.io_add_watch(
                conn.fileno(),
                GLib.PRIORITY_DEFAULT,
                GLib.IO_IN | GLib.IO_HUP | GLib.IO_ERR,
                self._on_client_io,
                conn,
            )
            self.client_watches[conn.fileno()] = wid
            self.clients.append(conn)
            try:
                snap = (json.dumps(self.state, separators=(",", ":")) + "\n").encode("utf-8")
                conn.sendall(snap)
            except OSError:
                self._remove_client(conn)
        return True

    def _on_client_io(self, _fd: int, cond: GLib.IOCondition, conn: socket.socket) -> bool:
        if cond & (GLib.IO_HUP | GLib.IO_ERR):
            self._remove_client(conn)
            return False
        try:
            data = conn.recv(4096)
        except BlockingIOError:
            return True
        except OSError:
            self._remove_client(conn)
            return False
        if not data:
            self._remove_client(conn)
            return False
        for raw_line in data.splitlines():
            raw_line = raw_line.strip()
            if not raw_line:
                continue
            try:
                req = json.loads(raw_line.decode("utf-8"))
            except Exception:
                continue
            if isinstance(req, dict):
                resp = self._handle_request(req)
                if req.get("reply"):
                    try:
                        conn.sendall((json.dumps(resp) + "\n").encode("utf-8"))
                    except OSError:
                        self._remove_client(conn)
                        return False
        return True

    def _discover_bluez_device(self) -> bool:
        try:
            res = self.bus.call_sync(
                "org.bluez",
                "/",
                "org.freedesktop.DBus.ObjectManager",
                "GetManagedObjects",
                None,
                GLib.VariantType("(a{oa{sa{sv}}})"),
                Gio.DBusCallFlags.NONE,
                3000,
                None,
            )
        except Exception as exc:
            self.state["error"] = f"BlueZ unavailable: {exc}"
            return False

        objects = res.unpack()[0]
        best_path = None
        best_props = None
        best_score = -1
        best_batt = None

        for path, ifaces in objects.items():
            dev = ifaces.get("org.bluez.Device1")
            if not dev or dev.get("Paired") is not True:
                continue
            uuids = [u.lower() for u in (dev.get("UUIDs") or [])]
            name = str(dev.get("Alias") or dev.get("Name") or "")
            is_realme = "realme buds" in name.lower() or OPO_UUID in uuids
            if not is_realme:
                continue
            score = 0
            if dev.get("Connected"):
                score += 10
            if OPO_UUID in uuids:
                score += 4
            if "realme buds" in name.lower():
                score += 2
            if path == self.device_path or score > best_score:
                best_score = score
                best_path = path
                best_props = dev
                batt_iface = ifaces.get("org.bluez.Battery1")
                best_batt = int(batt_iface["Percentage"]) if batt_iface and "Percentage" in batt_iface else None
                if path == self.device_path:
                    break

        if best_path != self.device_path:
            self.state = self._empty_state()
        if best_path and best_props:
            self.device_path = best_path
            self.state["found"] = True
            self.state["address"] = str(best_props.get("Address") or "")[:32]
            self.state["name"] = str(best_props.get("Alias") or best_props.get("Name") or "realme Buds Air 5")[:64]
            self.state["connected"] = bool(best_props.get("Connected"))
            self.state["bluezBattery"] = best_batt
        else:
            self.device_path = None
            self.state["found"] = False
            self.state["connected"] = False
            self.state["bluezBattery"] = None
        return True

    def _subscribe_bluez(self) -> None:
        self.bus.signal_subscribe(
            "org.bluez",
            "org.freedesktop.DBus.Properties",
            "PropertiesChanged",
            None,
            None,
            Gio.DBusSignalFlags.NONE,
            self._on_bluez_props_changed,
        )
        for signal in ("InterfacesAdded", "InterfacesRemoved"):
            self.bus.signal_subscribe(
                "org.bluez",
                "org.freedesktop.DBus.ObjectManager",
                signal,
                None,
                None,
                Gio.DBusSignalFlags.NONE,
                lambda *_: self._refresh_bluez_and_sync(),
            )

    def _refresh_bluez_and_sync(self) -> bool:
        previous_path = self.device_path
        was_connected = self.state["connected"]
        if not self._discover_bluez_device():
            self._broadcast()
            return False
        device_changed = previous_path != self.device_path
        if device_changed or (was_connected and not self.state["connected"]):
            self._close_rfcomm()
        if self.state["connected"] and (device_changed or not was_connected):
            self.connect_attempt = 0
            self._schedule_rfcomm_connect(400)
        self._broadcast()
        return True

    def _on_bluez_props_changed(
        self,
        _conn: Gio.DBusConnection,
        _sender: str,
        path: str,
        _iface: str,
        _sig: str,
        params: GLib.Variant,
    ) -> None:
        iface_name, changed, invalidated = params.unpack()
        eligibility_properties = ("Paired", "UUIDs", "Alias", "Name")
        if iface_name == "org.bluez.Device1" and any(
            key in changed or key in invalidated for key in eligibility_properties
        ):
            self._refresh_bluez_and_sync()
            return
        if path != self.device_path:
            return
        if iface_name == "org.bluez.Battery1" and "Percentage" in changed:
            self.state["bluezBattery"] = int(changed["Percentage"])
            self._broadcast()
        elif iface_name == "org.bluez.Device1":
            if "Connected" in changed:
                now_conn = bool(changed["Connected"])
                self.state["connected"] = now_conn
                if now_conn:
                    self.state["error"] = ""
                    self.connect_attempt = 0
                    self._schedule_rfcomm_connect(450)
                else:
                    self._close_rfcomm()
                    self.state["rfcommReady"] = False
            self._broadcast()

    def _schedule_rfcomm_connect(self, delay_ms: int) -> None:
        if self.reconnect_timer_id is not None:
            GLib.source_remove(self.reconnect_timer_id)
            self.reconnect_timer_id = None
        self.reconnect_timer_id = GLib.timeout_add(delay_ms, self._try_rfcomm_connect)

    def _try_rfcomm_connect(self) -> bool:
        self.reconnect_timer_id = None
        if self.rfcomm_sock is not None or not self._refresh_bluez_and_sync():
            return False
        if not self.state["connected"] or self.reconnect_timer_id is not None:
            return False
        addr = self.state["address"]
        last_err = None
        for ch in RFCOMM_CHANNELS:
            s = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_STREAM, socket.BTPROTO_RFCOMM)
            s.settimeout(2.5)
            try:
                s.connect((addr, ch))
                s.setblocking(False)
                self.rfcomm_sock = s
                self.rx_buf.clear()
                self.rfcomm_watch = GLib.io_add_watch(
                    s.fileno(),
                    GLib.IO_IN | GLib.IO_HUP | GLib.IO_ERR,
                    self._on_rfcomm_io,
                )
                self.state["rfcommReady"] = True
                self.state["error"] = ""
                self.connect_attempt = 0
                self._run_init_sequence()
                if self.poll_timer_id is None:
                    self.poll_timer_id = GLib.timeout_add_seconds(90, self._periodic_poll)
                self._broadcast()
                return False
            except OSError as exc:
                last_err = exc
                try:
                    s.close()
                except OSError:
                    pass

        self.state["rfcommReady"] = False
        self.connect_attempt += 1
        if last_err is not None:
            self.state["error"] = f"RFCOMM connect pending ({last_err.strerror or last_err})"
        self._broadcast()
        if self.state["connected"] and self.connect_attempt < 6:
            self._schedule_rfcomm_connect(min(8000, 1500 * self.connect_attempt))
        return False

    def _close_rfcomm(self) -> None:
        if self.reconnect_timer_id is not None:
            GLib.source_remove(self.reconnect_timer_id)
            self.reconnect_timer_id = None
        if self.tx_timer_id is not None:
            GLib.source_remove(self.tx_timer_id)
            self.tx_timer_id = None
        if self.poll_timer_id is not None:
            GLib.source_remove(self.poll_timer_id)
            self.poll_timer_id = None
        self.tx_queue.clear()
        if self.rfcomm_watch is not None:
            GLib.source_remove(self.rfcomm_watch)
            self.rfcomm_watch = None
        if self.rfcomm_sock is not None:
            try:
                self.rfcomm_sock.close()
            except OSError:
                pass
            self.rfcomm_sock = None
        self.rx_buf.clear()
        self.state["rfcommReady"] = False
        self.state["finding"] = False
        self.wear_received_at.clear()
        for earbud in EARBUDS:
            self.state[earbud]["wear"] = "unknown"

    def _queue_cmd(self, cmd: int, payload: bytes = b"", seq: int | None = None) -> None:
        if self.rfcomm_sock is None:
            return
        if seq is None:
            seq = self._next_seq()
        self.tx_queue.append((cmd, seq, payload))
        if self.tx_timer_id is None:
            self.tx_timer_id = GLib.timeout_add(90, self._drain_tx_queue)

    def _drain_tx_queue(self) -> bool:
        if not self.tx_queue or self.rfcomm_sock is None:
            self.tx_timer_id = None
            return False
        cmd, seq, payload = self.tx_queue.pop(0)
        if cmd == FIND_COMMAND and payload == b"\x01":
            error = self._ring_start_error()
            if error:
                self._report_ring_blocked(error)
                return True
        frame = build_frame(cmd, seq, payload)
        try:
            self.rfcomm_sock.sendall(frame)
        except OSError as exc:
            if exc.errno in (errno.EAGAIN, errno.EWOULDBLOCK):
                self.tx_queue.insert(0, (cmd, seq, payload))
                return True
            self._close_rfcomm()
            self.state["error"] = f"RFCOMM write failed: {exc}"
            self._broadcast()
            if self.state["connected"]:
                self._schedule_rfcomm_connect(2000)
            self.tx_timer_id = None
            return False
        if cmd == FIND_COMMAND:
            self.state["finding"] = payload == b"\x01"
            self.state["error"] = ""
            self._broadcast()
        if not self.tx_queue:
            self.tx_timer_id = None
            return False
        return True

    def _run_init_sequence(self) -> None:
        self._queue_cmd(0x0100)
        self._queue_cmd(0x0103)
        self._queue_cmd(0x0105)
        self._queue_cmd(0x0205, bytes([4, 0x01, 0x02, 0x03, 0x05]))
        self._queue_refresh_queries()

    def _queue_refresh_queries(self) -> None:
        self._queue_cmd(0x0106, seq=0xF0)
        self._queue_cmd(0x0109, seq=0xF2)
        self._queue_cmd(0x010C, b"\x01\x01")
        self._queue_cmd(0x010C, b"\x02\x01")
        feature_ids = [0x05, 0x04, 0x06, 0x09, 0x11, 0x1A, 0x1D]
        self._queue_cmd(0x010D, bytes([len(feature_ids)] + feature_ids))
        self._queue_cmd(0x010F)
        self._queue_cmd(0x0124)
        self._queue_cmd(0x0114)

    def _periodic_poll(self) -> bool:
        if not self.state["connected"] or self.rfcomm_sock is None:
            self.poll_timer_id = None
            return False
        self._queue_cmd(0x0106, seq=0xF0)
        self._queue_cmd(0x0109, seq=0xF2)
        return True

    def _on_rfcomm_io(self, _fd: int, cond: GLib.IOCondition) -> bool:
        if cond & (GLib.IO_HUP | GLib.IO_ERR):
            self._close_rfcomm()
            self._broadcast()
            if self.state["connected"]:
                self._schedule_rfcomm_connect(2500)
            return False
        if self.rfcomm_sock is None:
            return False
        try:
            chunk = self.rfcomm_sock.recv(4096)
        except BlockingIOError:
            return True
        except OSError:
            self._close_rfcomm()
            self._broadcast()
            if self.state["connected"]:
                self._schedule_rfcomm_connect(2500)
            return False
        if not chunk:
            self._close_rfcomm()
            self._broadcast()
            if self.state["connected"]:
                self._schedule_rfcomm_connect(2500)
            return False

        self.rx_buf.extend(chunk)
        changed = False
        while True:
            aa = self.rx_buf.find(0xAA)
            if aa < 0:
                self.rx_buf.clear()
                break
            if aa > 0:
                del self.rx_buf[:aa]
            if len(self.rx_buf) < 4:
                break
            dec = decode_leb128(self.rx_buf, 1)
            if dec is None:
                break
            total_len, len_bytes = dec
            if total_len < 7 or total_len > 4096:
                del self.rx_buf[:1]
                continue
            frame_end = 1 + len_bytes + total_len
            if len(self.rx_buf) < frame_end:
                break
            frame = bytes(self.rx_buf[:frame_end])
            del self.rx_buf[:frame_end]
            body = frame[1 + len_bytes :]
            # Normal message has slice=0x00, reserved=0x00, cmd(2), seq(1), plen(2)
            if len(body) >= 7 and body[0] == 0x00 and body[1] == 0x00:
                cmd, seq, plen = struct.unpack("<HBH", body[2:7])
                payload = body[7 : 7 + plen]
                if self._handle_frame(cmd, seq, payload):
                    changed = True
        if changed:
            self._broadcast()
        return True

    def _parse_battery_entries(self, data: bytes) -> bool:
        if len(data) < 1:
            return False
        count = data[0]
        if count == 0 or len(data) < 1 + count * 2:
            return False
        changed = False
        for i in range(count):
            part = data[1 + i * 2]
            raw = data[2 + i * 2]
            level = raw & 0x7F
            charging = bool(raw & 0x80)
            if part == 1:
                new_val = level if level > 0 else self.state["left"]["battery"]
                if self.state["left"]["battery"] != new_val or self.state["left"]["charging"] != charging:
                    self.state["left"]["battery"] = new_val
                    self.state["left"]["charging"] = charging
                    changed = True
            elif part == 2:
                new_val = level if level > 0 else self.state["right"]["battery"]
                if self.state["right"]["battery"] != new_val or self.state["right"]["charging"] != charging:
                    self.state["right"]["battery"] = new_val
                    self.state["right"]["charging"] = charging
                    changed = True
            elif part == 3:
                new_val = level if level > 0 else None
                if self.state["case"]["battery"] != new_val or self.state["case"]["charging"] != charging:
                    self.state["case"]["battery"] = new_val
                    self.state["case"]["charging"] = charging
                    changed = True
        return changed

    def _parse_wear_entries(self, data: bytes) -> bool:
        if len(data) < 1:
            return False
        count = data[0]
        if count == 0 or len(data) < 1 + count * 2:
            return False
        changed = False
        received_at = time.monotonic()
        for i in range(count):
            part = data[1 + i * 2]
            st = data[2 + i * 2]
            if 1 <= part <= len(EARBUDS):
                earbud = EARBUDS[part - 1]
                wear = decode_wear_state(st)
                self.wear_received_at[earbud] = received_at
                if self.state[earbud]["wear"] != wear:
                    self.state[earbud]["wear"] = wear
                    changed = True
            elif part == 3:
                lid_open = bool(st & 0x04)
                if self.state["case"]["lidOpen"] != lid_open:
                    self.state["case"]["lidOpen"] = lid_open
                    changed = True
        return changed

    def _parse_anc_mode(self, raw_bytes: bytes) -> bool:
        if not raw_bytes:
            return False
        val = int.from_bytes(raw_bytes[:4], "little")
        name = ANC_MASK_TO_NAME.get(val)
        if not name:
            # Handle lowest set bit if multiple bits appear
            for bit_mask, mode_name in ANC_MASK_TO_NAME.items():
                if val & bit_mask:
                    name = mode_name
                    break
        if not name:
            return False
        changed = self.state["ancMode"] != name
        self.state["ancMode"] = name
        if name.startswith("anc_") and self.state["lastAncSubmode"] != name:
            self.state["lastAncSubmode"] = name
            changed = True
        return changed

    def _handle_frame(self, cmd: int, seq: int, payload: bytes) -> bool:
        # Bud-initiated time query
        if cmd == 0x0500:
            reply = b"\x00" + struct.pack("<I", int(time.time()))
            self._queue_cmd(0x8500, reply, seq=seq)
            return False

        # Feature push 0x0503 <count> [<id> <val>]...
        if cmd == 0x0503 and len(payload) >= 1:
            cnt = payload[0]
            changed = False
            for i in range(cnt):
                idx = 1 + i * 2
                if idx + 1 >= len(payload):
                    break
                fid, fval = payload[idx], payload[idx + 1]
                fname = FEATURE_ID_TO_NAME.get(fid)
                if fname and self.state["features"].get(fname) != bool(fval):
                    self.state["features"][fname] = bool(fval)
                    changed = True
            return changed

        # EQ push 0x0504 <id>
        if cmd == 0x0504 and len(payload) >= 1:
            eq_id = payload[0]
            if self.state["eqPreset"] != eq_id:
                self.state["eqPreset"] = eq_id
                return True
            return False

        # Push 0x0204
        if cmd == 0x0204 and len(payload) >= 2:
            ev = payload[0]
            body = payload[1:]
            if ev == 0x01:
                return self._parse_battery_entries(body)
            if ev == 0x02:
                return self._parse_wear_entries(body)
            if ev == 0x03 and len(body) >= 3:
                if body[0] == 0x01 and body[1] == 0x01:
                    return self._parse_anc_mode(body[2:])
                if body[0] == 0x02 and len(body) >= 3:
                    mask = int.from_bytes(body[2:6], "little")
                    if self.state["holdMask"] != mask:
                        self.state["holdMask"] = mask
                        return True
            if ev == 0x05 and len(body) >= 1:
                gm = bool(body[-1])
                if self.state["features"]["game_mode"] != gm:
                    self.state["features"]["game_mode"] = gm
                    return True
            return False

        # Firmware version 0x8105
        if cmd == 0x8105 and len(payload) >= 2 and payload[0] == 0x00:
            try:
                text = payload[2:].decode("utf-8", errors="ignore")
                parts = text.split(",")
                vers = []
                for i in range(0, len(parts) - 2, 3):
                    if parts[i + 1] == "2" and parts[i + 2] != "0":
                        vers.append(parts[i + 2])
                fw = " · ".join(vers[:2]) if vers else ""
                if fw and self.state["firmware"] != fw:
                    self.state["firmware"] = fw[:48]
                    return True
            except Exception:
                pass
            return False

        # Battery reply 0x8106
        if cmd == 0x8106 and len(payload) >= 2 and payload[0] == 0x00:
            return self._parse_battery_entries(payload[1:])

        # Wearing reply 0x8109
        if cmd == 0x8109 and len(payload) >= 2:
            if payload[0] == 0x00:
                return self._parse_wear_entries(payload[1:])
            return self._parse_wear_entries(payload)

        # ANC / hold reply 0x810C
        if cmd == 0x810C and len(payload) >= 4 and payload[0] == 0x00:
            if payload[1] == 0x01 and payload[2] == 0x01:
                return self._parse_anc_mode(payload[3:])
            if payload[1] == 0x02 and payload[2] == 0x01:
                mask = int.from_bytes(payload[3:7], "little")
                if self.state["holdMask"] != mask:
                    self.state["holdMask"] = mask
                    return True
            return False

        # Features reply 0x810D
        if cmd == 0x810D and len(payload) >= 2 and payload[0] == 0x00:
            cnt = payload[1]
            changed = False
            for i in range(cnt):
                idx = 2 + i * 2
                if idx + 1 >= len(payload):
                    break
                fid, fval = payload[idx], payload[idx + 1]
                fname = FEATURE_ID_TO_NAME.get(fid)
                if fname and self.state["features"].get(fname) != bool(fval):
                    self.state["features"][fname] = bool(fval)
                    changed = True
            return changed

        # Current EQ 0x810F
        if cmd == 0x810F and len(payload) >= 2 and payload[0] == 0x00:
            eq_id = payload[1]
            if self.state["eqPreset"] != eq_id:
                self.state["eqPreset"] = eq_id
                return True
            return False

        # Current codec 0x8114
        if cmd == 0x8114 and len(payload) >= 2 and payload[0] == 0x00:
            cname = CODEC_NAMES.get(payload[1], f"Codec {payload[1]}")
            if self.state["codec"] != cname:
                self.state["codec"] = cname
                return True
            return False

        # BassWave level 0x8124
        if cmd == 0x8124 and len(payload) >= 4 and payload[0] == 0x00:
            lvl = struct.unpack("b", bytes([payload[3]]))[0]
            if self.state["bassLevel"] != lvl:
                self.state["bassLevel"] = lvl
                return True
            return False

        # Write acks
        if cmd == 0x8404 and len(payload) >= 1:
            st = payload[0]
            if st == 0x0E:
                self.state["error"] = "Put at least one earbud in your ear to change ANC"
                self._queue_cmd(0x010C, b"\x01\x01")
                return True
            if st != 0x00:
                self.state["error"] = f"ANC write refused (0x{st:02X})"
                self._queue_cmd(0x010C, b"\x01\x01")
                return True
            self.state["error"] = ""
            self._queue_cmd(0x010C, b"\x01\x01")
            return True

        if cmd == 0x8403 and len(payload) >= 1:
            st = payload[0]
            if st != 0x00:
                self.state["error"] = f"Setting refused by earbuds (0x{st:02X})"
            else:
                self.state["error"] = ""
            feature_ids = [0x05, 0x04, 0x06, 0x09, 0x11, 0x1A, 0x1D]
            self._queue_cmd(0x010D, bytes([len(feature_ids)] + feature_ids))
            return True

        if cmd == 0x8406 and len(payload) >= 1:
            self.state["error"] = "" if payload[0] == 0 else f"EQ write refused (0x{payload[0]:02X})"
            self._queue_cmd(0x010F)
            return True

        if cmd == 0x841B and len(payload) >= 1:
            self.state["error"] = "" if payload[0] == 0 else f"BassWave write refused (0x{payload[0]:02X})"
            self._queue_cmd(0x0124)
            return True

        return False

    def _call_bluez_device(self, method: str) -> tuple[bool, str]:
        if method == "Connect":
            previous_path = self.device_path
            if not self._refresh_bluez_and_sync():
                return False, self.state["error"]
            if previous_path and self.device_path != previous_path:
                return False, "Selected earbuds are no longer available"
        if not self.device_path:
            return False, "No paired realme Buds found"
        try:
            self.bus.call(
                "org.bluez",
                self.device_path,
                "org.bluez.Device1",
                method,
                None,
                None,
                Gio.DBusCallFlags.NONE,
                10000,
                None,
                None,
            )
            return True, "ok"
        except Exception as exc:
            return False, str(exc)

    def _ring_start_error(self) -> str:
        now = time.monotonic()
        if any(self.state[earbud]["wear"] == "in_ear" for earbud in EARBUDS):
            return "Remove both earbuds before ringing them"
        for earbud in EARBUDS:
            received_at = self.wear_received_at.get(earbud)
            if (
                self.state[earbud]["wear"] not in ("out_of_ear", "in_case", "in_case_open")
                or received_at is None
                or now - received_at >= WEAR_FRESHNESS_SECONDS
            ):
                return "Checking whether both earbuds are out of your ears. Try again in a moment."
        return ""

    def _report_ring_blocked(self, error: str) -> None:
        self.state["error"] = error
        self._queue_cmd(0x0109, seq=0xF2)
        self._broadcast()

    def _handle_request(self, req: dict) -> dict:
        action = str(req.get("cmd") or "")
        if action == "state":
            return {"ok": True, "state": self.state}

        if action == "bt_connect":
            ok, msg = self._call_bluez_device("Connect")
            if not ok:
                self.state["error"] = msg[:120]
                self._broadcast()
            return {"ok": ok, "message": msg}

        if action == "bt_disconnect":
            self._close_rfcomm()
            ok, msg = self._call_bluez_device("Disconnect")
            self._broadcast()
            return {"ok": ok, "message": msg}

        if action == "refresh":
            self._refresh_bluez_and_sync()
            if self.rfcomm_sock is not None:
                self._queue_refresh_queries()
            elif self.state["connected"]:
                self._schedule_rfcomm_connect(50)
            return {"ok": True}

        if self.rfcomm_sock is None:
            return {"ok": False, "error": "Earbuds not connected"}

        if action == "set_anc":
            mode = str(req.get("mode") or "")
            mask = ANC_NAME_TO_MASK.get(mode)
            if mask is None:
                return {"ok": False, "error": f"Unknown ANC mode: {mode}"}
            self.state["error"] = ""
            self._queue_cmd(0x0404, bytes([0x01, 0x01, mask]))
            return {"ok": True}

        if action == "cycle_anc":
            cur = self.state["ancMode"]
            if cur == "off":
                target = self.state.get("lastAncSubmode") or "anc_deep"
            elif cur.startswith("anc_"):
                target = "transparency"
            else:
                target = "off"
            mask = ANC_NAME_TO_MASK[target]
            self.state["error"] = ""
            self._queue_cmd(0x0404, bytes([0x01, 0x01, mask]))
            return {"ok": True, "mode": target}

        if action == "set_eq":
            try:
                preset = int(req.get("preset", 0))
            except (TypeError, ValueError):
                return {"ok": False, "error": "Invalid preset"}
            if preset < 0 or preset > 3:
                return {"ok": False, "error": "Preset out of range"}
            self._queue_cmd(0x0406, bytes([preset]))
            return {"ok": True}

        if action == "set_bass_level":
            try:
                lvl = max(-5, min(5, int(req.get("level", 0))))
            except (TypeError, ValueError):
                return {"ok": False, "error": "Invalid level"}
            raw_lvl = struct.pack("b", lvl)[0]
            self._queue_cmd(0x041B, bytes([0xFB, 0x05, raw_lvl]))
            return {"ok": True}

        if action == "set_feature":
            name = str(req.get("name") or "")
            fid = FEATURE_NAME_TO_ID.get(name)
            if fid is None:
                return {"ok": False, "error": f"Unknown feature: {name}"}
            enabled = 1 if req.get("enabled") else 0
            self._queue_cmd(0x0403, bytes([fid, enabled]))
            if name == "game_mode":
                # Game mode applies ~500-1000ms after ack
                GLib.timeout_add(1100, lambda: (self._queue_cmd(0x010D, bytes([2, 0x05, 0x06])), False)[1])
            return {"ok": True}

        if action == "set_find":
            enabled = bool(req.get("enabled"))
            if enabled:
                error = self._ring_start_error()
                if error:
                    self._report_ring_blocked(error)
                    return {"ok": False, "error": error}
            self.tx_queue = [entry for entry in self.tx_queue if entry[0] != FIND_COMMAND]
            self._queue_cmd(FIND_COMMAND, bytes([int(enabled)]))
            return {"ok": True}

        return {"ok": False, "error": f"Unknown cmd: {action}"}

    def run(self) -> None:
        try:
            self._setup_unix_server()
            self._schedule_idle_shutdown()
            self._discover_bluez_device()
            self._subscribe_bluez()
            if self.state["connected"]:
                self._schedule_rfcomm_connect(100)
            self._broadcast()
            self.loop.run()
        except KeyboardInterrupt:
            pass
        finally:
            self._close_rfcomm()
            self._close_unix_server()


def run_daemon() -> int:
    os.makedirs(RUNTIME_DIR, exist_ok=True)
    lock_fd = os.open(LOCK_PATH, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return 0
        BudsDaemon().run()
    finally:
        os.close(lock_fd)
    return 0


def ensure_daemon() -> bool:
    if os.path.exists(SOCK_PATH):
        try:
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            s.settimeout(0.8)
            s.connect(SOCK_PATH)
            s.close()
            return True
        except OSError:
            pass
    subprocess.Popen(
        [sys.executable, os.path.abspath(__file__), "--daemon"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    for _ in range(30):
        if os.path.exists(SOCK_PATH):
            try:
                s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                s.settimeout(0.8)
                s.connect(SOCK_PATH)
                s.close()
                return True
            except OSError:
                pass
        time.sleep(0.1)
    return False


def stream_client() -> int:
    while True:
        if not ensure_daemon():
            print(json.dumps({"connected": False, "error": "Failed to start helper"}), flush=True)
            time.sleep(3)
            continue
        try:
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            s.connect(SOCK_PATH)
            f = s.makefile("r", encoding="utf-8", buffering=1)
            for line in f:
                line = line.strip()
                if line:
                    print(line, flush=True)
        except OSError:
            time.sleep(1.0)
        except KeyboardInterrupt:
            return 0


def send_cmd(req: dict) -> int:
    if not ensure_daemon():
        print(json.dumps({"ok": False, "error": "Helper unavailable"}), flush=True)
        return 1
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
        conn.settimeout(3.0)
        conn.connect(SOCK_PATH)
        request = {**req, "reply": True}
        conn.sendall((json.dumps(request) + "\n").encode("utf-8"))
        with conn.makefile("r", encoding="utf-8") as replies:
            for line in replies:
                # The initial snapshot and later broadcasts share this socket.
                if "ok" in json.loads(line):
                    print(line.strip(), flush=True)
                    return 0
    return 1


def main() -> int:
    parser = argparse.ArgumentParser(add_help=True)
    parser.add_argument("--daemon", action="store_true")
    parser.add_argument("--stream", action="store_true")
    sub = parser.add_subparsers(dest="subcmd")

    sub.add_parser("state")
    cmd_p = sub.add_parser("cmd")
    cmd_p.add_argument("action")
    cmd_p.add_argument("arg1", nargs="?")
    cmd_p.add_argument("arg2", nargs="?")

    args = parser.parse_args()
    if args.daemon:
        return run_daemon()
    if args.stream:
        return stream_client()
    if args.subcmd == "state":
        return send_cmd({"cmd": "state"})
    if args.subcmd == "cmd":
        act = args.action
        if act in ("refresh", "cycle_anc", "bt_connect", "bt_disconnect"):
            return send_cmd({"cmd": act})
        if act == "anc" and args.arg1:
            return send_cmd({"cmd": "set_anc", "mode": args.arg1})
        if act == "eq" and args.arg1 is not None:
            return send_cmd({"cmd": "set_eq", "preset": int(args.arg1)})
        if act == "bass" and args.arg1 is not None:
            return send_cmd({"cmd": "set_bass_level", "level": int(args.arg1)})
        if act == "feature" and args.arg1 and args.arg2 is not None:
            return send_cmd({"cmd": "set_feature", "name": args.arg1, "enabled": args.arg2 in ("1", "true", "on")})
        if act == "find" and args.arg1 is not None:
            return send_cmd({"cmd": "set_find", "enabled": args.arg1 in ("1", "true", "on")})
        parser.error("Invalid cmd arguments")
    parser.print_help()
    return 1


if __name__ == "__main__":
    sys.exit(main())
