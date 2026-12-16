# -*- coding: utf-8 -*-
"""键盘一生 · 桌面版
深色界面，记录陪伴时长、按键次数、软件/游戏使用时间。
"""

import os
import re
import sys
import time
import json
import sqlite3
import threading
import ctypes
from ctypes import wintypes
import subprocess
from datetime import datetime, timedelta
from collections import deque

try:
    ctypes.windll.shcore.SetProcessDpiAwareness(0)
except Exception:
    pass

import customtkinter as ctk
from tkinter import Canvas
import win32gui
import win32process
import psutil
import winreg
from pynput import keyboard

if getattr(sys, "frozen", False):
    BASE_DIR = os.path.dirname(os.path.abspath(sys.executable))
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "keyboard_life.db")
ICON_PATH = os.path.join(BASE_DIR, "icon.ico")

BG = "#0A0C10"
SIDEBAR = "#0E1116"
CARD = "#141A22"
CARD2 = "#1B222C"
LINE = "#232B36"
TEXT = "#E9EDF3"
MUTED = "#7F8A9A"
ACCENT = "#FF4A45"
GREEN = "#36D399"
BLUE = "#4C9AFF"


def blend_hex(c1, c2, t):
    """把颜色 c1 向 c2 过渡，t≈0 保持 c1，t≈1 变成 c2"""
    t = max(0.0, min(1.0, t))
    a = [int(c1[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(c2[i:i + 2], 16) for i in (1, 3, 5)]
    v = [int(a[k] + (b[k] - a[k]) * t) for k in range(3)]
    return "#{:02X}{:02X}{:02X}".format(*v)

FONT = "Microsoft YaHei UI"
FLUSH_INTERVAL = 30
FG_INTERVAL = 2
IDLE_LIMIT = 180  # 空闲超过 180 秒不计入陪伴时间

SPECIAL_KEYS = {
    "space": "空格", "enter": "回车", "shift": "Shift", "shift_r": "Shift",
    "ctrl": "Ctrl", "ctrl_l": "Ctrl", "alt": "Alt", "alt_l": "Alt", "alt_gr": "Alt",
    "tab": "Tab", "esc": "Esc", "backspace": "退格", "caps_lock": "Caps Lock",
    "delete": "Delete", "up": "↑", "down": "↓", "left": "←", "right": "→",
    "home": "Home", "end": "End", "page_up": "PgUp", "page_down": "PgDn",
    "insert": "Insert", "num_lock": "Num Lock", "print_screen": "PrtSc",
    "f1": "F1", "f2": "F2", "f3": "F3", "f4": "F4", "f5": "F5", "f6": "F6",
    "f7": "F7", "f8": "F8", "f9": "F9", "f10": "F10", "f11": "F11", "f12": "F12",
}


# ---------------- Raw Input 设备识别 ----------------

WM_INPUT = 0x00FF
RIDEV_INPUTSINK = 0x00000100
RID_INPUT = 0x10000003
RIDI_DEVICENAME = 0x20000007
RI_KEY_BREAK = 0x01

VK_NAMES = {
    0x08: "退格", 0x09: "Tab", 0x0D: "回车", 0x10: "Shift", 0x11: "Ctrl",
    0x12: "Alt", 0x13: "Pause", 0x14: "Caps Lock", 0x1B: "Esc", 0x20: "空格",
    0x21: "PgUp", 0x22: "PgDn", 0x23: "End", 0x24: "Home",
    0x25: "←", 0x26: "↑", 0x27: "→", 0x28: "↓", 0x2C: "PrtSc", 0x2D: "Insert",
    0x2E: "Delete", 0x5B: "Win", 0x5C: "Win", 0x5D: "菜单",
    0x90: "Num Lock", 0x91: "Scroll Lock",
    0xA0: "Shift", 0xA1: "Shift", 0xA2: "Ctrl", 0xA3: "Ctrl", 0xA4: "Alt", 0xA5: "Alt",
    0xBA: ";", 0xBB: "=", 0xBC: ",", 0xBD: "-", 0xBE: ".", 0xBF: "/",
    0xC0: "`", 0xDB: "[", 0xDC: "\\", 0xDD: "]", 0xDE: "'",
}


def vk_name(vk):
    if 0x30 <= vk <= 0x39 or 0x41 <= vk <= 0x5A:
        return chr(vk)
    if 0x60 <= vk <= 0x69:
        return f"小键盘{vk - 0x60}"
    if 0x70 <= vk <= 0x87:
        return f"F{vk - 0x6F}"
    return VK_NAMES.get(vk, f"VK{vk:02X}")


class RAWINPUTDEVICE(ctypes.Structure):
    _fields_ = [("usUsagePage", wintypes.USHORT),
                ("usUsage", wintypes.USHORT),
                ("dwFlags", wintypes.DWORD),
                ("hwndTarget", ctypes.c_void_p)]


class RAWINPUTHEADER(ctypes.Structure):
    _fields_ = [("dwType", wintypes.DWORD),
                ("dwSize", wintypes.DWORD),
                ("hDevice", wintypes.HANDLE),
                ("wParam", wintypes.WPARAM)]


class RAWKEYBOARD(ctypes.Structure):
    _fields_ = [("MakeCode", wintypes.USHORT),
                ("Flags", wintypes.USHORT),
                ("Reserved", wintypes.USHORT),
                ("VKey", wintypes.USHORT),
                ("Message", wintypes.UINT),
                ("ExtraInformation", wintypes.ULONG)]


def load_pnp_keyboard_names():
    """用 PnP 设备信息给 VID/PID 配上好看的名字"""
    try:
        cmd = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8; "
               "Get-CimInstance Win32_PnPEntity | "
               "Where-Object { $_.PNPClass -eq 'Keyboard' } | "
               "Select-Object Name,PNPDeviceID | ConvertTo-Json -Compress")
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command", cmd],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=15, creationflags=0x08000000)
        data = json.loads(out.stdout.strip() or "[]")
        if isinstance(data, dict):
            data = [data]
        mapping = {}
        for item in data:
            did = (item.get("PNPDeviceID") or "").upper()
            m = re.search(r"VID_([0-9A-F]{4})&PID_([0-9A-F]{4})", did)
            if m:
                mapping[(m.group(1), m.group(2))] = item.get("Name") or ""
        return mapping
    except Exception:
        return {}


PNP_NAMES = {}


def device_label(path):
    if not path:
        return "未知设备"
    up = path.upper()
    m = re.search(r"VID_([0-9A-F]{4})&PID_([0-9A-F]{4})", up)
    if m:
        key = (m.group(1), m.group(2))
        brand = KEYBOARD_BRANDS.get(key[0])
        name = PNP_NAMES.get(key)
        if brand:
            return f"{brand}（{key[0]}:{key[1]}）"
        if name and "HID" not in name.upper():
            return name
        return f"USB 键盘 {key[0]}:{key[1]}"
    if "ACPI" in up or "PNP0303" in up or "I8042" in up:
        return "笔记本内置键盘"
    return "内置键盘"


class RawKeyboardHook(threading.Thread):
    """独立隐藏窗口接收 WM_INPUT，按设备归因真实硬件按键"""

    def __init__(self, on_key):
        super().__init__(daemon=True)
        self.on_key = on_key
        self.ok = False
        self.error = ""
        self._down = set()
        self._devices = {}

    def _device_path(self, handle):
        if not handle:
            return ""
        if handle in self._devices:
            return self._devices[handle]
        size = ctypes.c_uint(0)
        ctypes.windll.user32.GetRawInputDeviceInfoW(
            handle, RIDI_DEVICENAME, None, ctypes.byref(size))
        path = ""
        if size.value:
            buf = ctypes.create_unicode_buffer(size.value)
            ctypes.windll.user32.GetRawInputDeviceInfoW(
                handle, RIDI_DEVICENAME, ctypes.cast(buf, ctypes.c_void_p),
                ctypes.byref(size))
            path = buf.value
        self._devices[handle] = path
        return path

    def run(self):
        try:
            user32 = ctypes.windll.user32
            user32.CreateWindowExW.restype = ctypes.c_void_p
            user32.CreateWindowExW.argtypes = [
                wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR,
                wintypes.DWORD, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p,
                ctypes.c_void_p, ctypes.c_void_p]
            user32.RegisterRawInputDevices.argtypes = [
                ctypes.POINTER(RAWINPUTDEVICE), ctypes.c_uint, ctypes.c_uint]
            user32.RegisterRawInputDevices.restype = wintypes.BOOL
            user32.GetRawInputData.argtypes = [
                ctypes.c_void_p, wintypes.UINT, ctypes.c_void_p,
                ctypes.POINTER(ctypes.c_uint), wintypes.UINT]
            user32.GetRawInputData.restype = wintypes.UINT
            user32.GetRawInputDeviceInfoW.argtypes = [
                ctypes.c_void_p, wintypes.UINT, ctypes.c_void_p,
                ctypes.POINTER(ctypes.c_uint)]
            user32.GetRawInputDeviceInfoW.restype = wintypes.UINT
            hwnd = user32.CreateWindowExW(
                0, "STATIC", "keyboard_life_raw", 0,
                -32000, -32000, 1, 1, None, None, None, None)
            if not hwnd:
                self.error = "CreateWindowExW failed"
                return
            rid = RAWINPUTDEVICE(1, 6, RIDEV_INPUTSINK, ctypes.c_void_p(hwnd))
            if not user32.RegisterRawInputDevices(
                    ctypes.byref(rid), 1, ctypes.sizeof(RAWINPUTDEVICE)):
                self.error = f"RegisterRawInputDevices err={ctypes.windll.kernel32.GetLastError()}"
                return
            self.ok = True
            msg = wintypes.MSG()
            while True:
                ret = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if ret == 0:
                    break
                if ret == -1:
                    self.error = "GetMessage failed"
                    break
                if msg.message == WM_INPUT:
                    try:
                        self._process_input(msg.lParam)
                    except Exception:
                        pass
        except Exception as exc:
            self.error = repr(exc)
            self.ok = False

    def _process_input(self, lparam):
        user32 = ctypes.windll.user32
        size = ctypes.c_uint(0)
        user32.GetRawInputData(lparam, RID_INPUT, None, ctypes.byref(size),
                               ctypes.sizeof(RAWINPUTHEADER))
        if not size.value:
            return
        buf = (ctypes.c_byte * size.value)()
        got = user32.GetRawInputData(lparam, RID_INPUT,
                                     ctypes.cast(buf, ctypes.c_void_p),
                                     ctypes.byref(size),
                                     ctypes.sizeof(RAWINPUTHEADER))
        if got != size.value:
            return
        hdr = ctypes.cast(buf, ctypes.POINTER(RAWINPUTHEADER)).contents
        if hdr.dwType != 1:
            return
        kb = ctypes.cast(ctypes.byref(buf, ctypes.sizeof(RAWINPUTHEADER)),
                         ctypes.POINTER(RAWKEYBOARD)).contents
        vk = kb.VKey
        if vk == 0 or vk == 0xFF:
            return
        if kb.Flags & RI_KEY_BREAK:
            self._down.discard(vk)
            return
        if vk in self._down:
            return
        self._down.add(vk)
        path = self._device_path(hdr.hDevice)
        self.on_key(vk_name(vk), device_label(path))


class LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]


def idle_seconds():
    try:
        info = LASTINPUTINFO()
        info.cbSize = ctypes.sizeof(LASTINPUTINFO)
        if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
            return 0.0
        tick = ctypes.windll.kernel32.GetTickCount()
        return max(0.0, (tick - info.dwTime) / 1000.0)
    except Exception:
        return 0.0


def normalize_key(key):
    try:
        ch = key.char
        if ch:
            return ch.upper() if ch.isalpha() else ch
    except AttributeError:
        pass
    raw = str(key)
    if raw.startswith("Key."):
        return SPECIAL_KEYS.get(raw[4:], raw[4:])
    return raw


def fmt_duration(seconds, short=False):
    seconds = max(0, int(seconds))
    h = seconds // 3600
    m = (seconds % 3600) // 60
    s = seconds % 60
    if short:
        if h:
            return f"{h} 小时 {m} 分"
        return f"{m} 分 {s} 秒"
    return f"{h:02d}:{m:02d}:{s:02d}"


def fmt_compact(seconds):
    seconds = max(0, int(seconds))
    h = seconds // 3600
    m = (seconds % 3600) // 60
    if h:
        return f"{h} 小时 {m} 分"
    if m:
        return f"{m} 分钟"
    return f"{seconds} 秒"


KEYBOARD_BRANDS = {
    "31E3": "Wooting",
    "373B": "外接机械键盘",
    "1532": "Razer",
    "046D": "罗技",
    "0955": "雷蛇",
}


_KB_CACHE = {"items": None, "ts": 0.0}


def detect_keyboards(force=False):
    """列出系统识别到的键盘，带 VID/PID 品牌信息和连接方式（结果缓存 5 分钟）"""
    cached = _KB_CACHE["items"]
    if not force and cached is not None and time.time() - _KB_CACHE["ts"] < 300:
        return cached
    try:
        cmd = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8; "
               "Get-CimInstance Win32_PnPEntity | "
               "Where-Object { $_.PNPClass -eq 'Keyboard' } | "
               "Select-Object Name,PNPDeviceID | ConvertTo-Json -Compress")
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command", cmd],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=15, creationflags=0x08000000)
        raw = out.stdout.strip()
        if not raw:
            _KB_CACHE["items"] = []
            _KB_CACHE["ts"] = time.time()
            return []
        data = json.loads(raw)
        if isinstance(data, dict):
            data = [data]
        seen = set()
        result = []
        for item in data:
            name = (item.get("Name") or "").strip()
            pid = (item.get("PNPDeviceID") or "").upper()
            if not name:
                continue
            m = re.search(r"VID_([0-9A-F]{4})&PID_([0-9A-F]{4})", pid)
            if m:
                key = f"{m.group(1)}:{m.group(2)}"
                if key in seen:
                    continue
                seen.add(key)
                brand = KEYBOARD_BRANDS.get(m.group(1))
                label = f"{brand}（USB {m.group(1)}:{m.group(2)}）" if brand \
                    else f"USB 键盘（{m.group(1)}:{m.group(2)}）"
                result.append({"label": label, "type": "USB 外接",
                               "wooting": m.group(1) == "31E3"})
            elif "ACPI" in pid or "I8042" in pid:
                if "internal" in seen:
                    continue
                seen.add("internal")
                result.append({"label": "笔记本内置键盘（PS/2）",
                               "type": "内置", "wooting": False})
        _KB_CACHE["items"] = result
        _KB_CACHE["ts"] = time.time()
        return result
    except Exception:
        return cached if cached is not None else []


def db_conn():
    conn = sqlite3.connect(DB_PATH, timeout=5, check_same_thread=False)
    return conn


def ensure_db():
    conn = db_conn()
    cur = conn.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            start_time TEXT,
            end_time TEXT,
            duration_seconds REAL DEFAULT 0
        )""")
    cur.execute("""
        CREATE TABLE IF NOT EXISTS key_counts (
            session_id INTEGER,
            key_name TEXT,
            count INTEGER DEFAULT 0,
            PRIMARY KEY (session_id, key_name)
        )""")
    cur.execute("""
        CREATE TABLE IF NOT EXISTS app_time (
            session_id INTEGER,
            app_name TEXT,
            seconds REAL DEFAULT 0,
            PRIMARY KEY (session_id, app_name)
        )""")
    cur.execute("""
        CREATE TABLE IF NOT EXISTS minute_stats (
            session_id INTEGER,
            minute TEXT,
            key_count INTEGER DEFAULT 0,
            PRIMARY KEY (session_id, minute)
        )""")
    cur.execute("""
        CREATE TABLE IF NOT EXISTS device_counts (
            session_id INTEGER,
            device TEXT,
            key_name TEXT,
            count INTEGER DEFAULT 0,
            PRIMARY KEY (session_id, device, key_name)
        )""")
    conn.commit()
    conn.close()


def get_foreground_app():
    try:
        hwnd = win32gui.GetForegroundWindow()
        if not hwnd:
            return "unknown"
        _, pid = win32process.GetWindowThreadProcessId(hwnd)
        name = psutil.Process(pid).name()
        if name.lower() == "explorer.exe":
            title = win32gui.GetWindowText(hwnd)
            return f"桌面" if not title else f"资源管理器"
        return name
    except Exception:
        return "unknown"


class Recorder:
    def __init__(self):
        ensure_db()
        self.conn = db_conn()
        self.lock = threading.Lock()
        self.start_time = datetime.now()
        self.session_start = time.time()
        self.today_seconds = 0.0
        self.session_seconds = 0.0
        self.paused = False
        self.running = True
        self.key_buffer = {}
        self.device_buffer = {}
        self.app_seconds = {}
        self.minute_buffer = {}
        self.recent_presses = deque()
        self.recent_events = deque(maxlen=40)
        self.current_app = "unknown"
        self.app_since = time.time()
        self.last_tick = time.time()
        self.session_id = self._new_session()
        # 清理上次异常退出（强杀/断电）遗留的未收尾记录
        try:
            self.conn.execute(
                "UPDATE sessions SET end_time=COALESCE(end_time, start_time) "
                "WHERE end_time IS NULL OR end_time=''")
            self.conn.commit()
        except Exception:
            pass
        self._last_raw = 0.0
        self._closed = False
        self._save_lock = threading.Lock()

        self.raw = RawKeyboardHook(self._on_raw_key)
        self.raw.start()
        self.raw_live = False
        self.hook_total = 0
        self.raw_total = 0
        self.listener = keyboard.Listener(on_press=self._on_press)
        self.listener.start()
        threading.Thread(target=self._fg_loop, daemon=True).start()
        threading.Thread(target=self._tick_loop, daemon=True).start()
        threading.Thread(target=self._flush_loop, daemon=True).start()

    def _new_session(self):
        cur = self.conn.cursor()
        cur.execute(
            "INSERT INTO sessions(start_time) VALUES (?)",
            (self.start_time.strftime("%Y-%m-%d %H:%M:%S"),),
        )
        self.conn.commit()
        return cur.lastrowid

    def _on_raw_key(self, name, device):
        self.raw_total += 1
        self._last_raw = time.time()
        with self.lock:
            if not self.raw_live:
                self.raw_live = True
                # 真实硬件输入出现后，清掉钩子的兜底计数，避免重复
                self.key_buffer.clear()
                self.minute_buffer.clear()
                self.recent_presses.clear()
        self._record_key(name, device)

    def _on_press(self, key):
        self.hook_total += 1
        if self.raw_live and time.time() - self._last_raw < 10:
            return
        self._record_key(normalize_key(key), None)

    def _record_key(self, name, device):
        if self.paused:
            return
        ts = time.time()
        with self.lock:
            self.key_buffer[name] = self.key_buffer.get(name, 0) + 1
            if device:
                key = (device, name)
                self.device_buffer[key] = self.device_buffer.get(key, 0) + 1
            minute = datetime.now().strftime("%Y-%m-%d %H:%M")
            self.minute_buffer[minute] = self.minute_buffer.get(minute, 0) + 1
            self.recent_presses.append(ts)
            self.recent_events.append((ts, name))
            while self.recent_presses and ts - self.recent_presses[0] > 60:
                self.recent_presses.popleft()

    def _tick_loop(self):
        while self.running:
            time.sleep(1)
            now = time.time()
            delta = now - self.last_tick
            self.last_tick = now
            if self.paused:
                continue
            if idle_seconds() < IDLE_LIMIT:
                with self.lock:
                    self.today_seconds += delta
                    self.session_seconds += delta

    def _fg_loop(self):
        while self.running:
            app = get_foreground_app()
            now = time.time()
            with self.lock:
                if app != self.current_app:
                    if not self.paused:
                        self.app_seconds[self.current_app] = (
                            self.app_seconds.get(self.current_app, 0) + (now - self.app_since)
                        )
                    self.current_app = app
                    self.app_since = now
            time.sleep(FG_INTERVAL)

    def _flush_loop(self):
        while self.running:
            time.sleep(FLUSH_INTERVAL)
            try:
                self.save()
            except Exception:
                pass

    def save(self):
        if self._closed:
            return
        with self._save_lock:
            self._save_locked()

    def _save_locked(self):
        with self.lock:
            keys = dict(self.key_buffer)
            devices = dict(self.device_buffer)
            apps = dict(self.app_seconds)
            minutes = dict(self.minute_buffer)
            if not self.paused:
                apps[self.current_app] = apps.get(self.current_app, 0) + (
                    time.time() - self.app_since
                )
                self.app_since = time.time()
            self.key_buffer.clear()
            self.device_buffer.clear()
            self.app_seconds.clear()
            self.minute_buffer.clear()
        cur = self.conn.cursor()
        for k, c in keys.items():
            cur.execute("""INSERT INTO key_counts(session_id, key_name, count) VALUES (?,?,?)
                ON CONFLICT(session_id, key_name) DO UPDATE SET count=count+excluded.count""",
                        (self.session_id, k, c))
        for a, s in apps.items():
            if s <= 0:
                continue
            cur.execute("""INSERT INTO app_time(session_id, app_name, seconds) VALUES (?,?,?)
                ON CONFLICT(session_id, app_name) DO UPDATE SET seconds=seconds+excluded.seconds""",
                        (self.session_id, a, s))
        for m, c in minutes.items():
            cur.execute("""INSERT INTO minute_stats(session_id, minute, key_count) VALUES (?,?,?)
                ON CONFLICT(session_id, minute) DO UPDATE SET key_count=key_count+excluded.key_count""",
                        (self.session_id, m, c))
        for (dev, k), c in devices.items():
            cur.execute("""INSERT INTO device_counts(session_id, device, key_name, count) VALUES (?,?,?,?)
                ON CONFLICT(session_id, device, key_name) DO UPDATE SET count=count+excluded.count""",
                        (self.session_id, dev, k, c))
        cur.execute("UPDATE sessions SET duration_seconds=? WHERE id=?",
                    (self.session_seconds, self.session_id))
        self.conn.commit()

    def set_paused(self, paused):
        self.paused = paused
        self.app_since = time.time()

    @property
    def key_rate(self):
        with self.lock:
            return len(self.recent_presses) if not self.paused else 0

    def snapshot(self):
        with self.lock:
            today_keys = sum(self.minute_buffer.values())
            return {
                "today_seconds": self.today_seconds,
                "session_seconds": self.session_seconds,
                "today_keys_live": today_keys,
                "key_rate": len(self.recent_presses) if not self.paused else 0,
                "current_app": self.current_app,
                "paused": self.paused,
                "idle": idle_seconds(),
                "events": list(self.recent_events),
            }

    def stop(self):
        self.running = False
        try:
            self.raw.running = False
        except Exception:
            pass
        try:
            self.listener.stop()
        except Exception:
            pass
        try:
            self.save()
            cur = self.conn.cursor()
            cur.execute("UPDATE sessions SET end_time=?, duration_seconds=? WHERE id=?",
                        (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), self.session_seconds, self.session_id))
            self.conn.commit()
            self.conn.close()
        except Exception:
            pass
        self._closed = True


# ---------------- 数据查询 ----------------

def q_totals():
    conn = db_conn()
    cur = conn.cursor()
    total_sec = cur.execute("SELECT COALESCE(SUM(duration_seconds),0) FROM sessions").fetchone()[0]
    total_keys = cur.execute("SELECT COALESCE(SUM(count),0) FROM key_counts").fetchone()[0]
    conn.close()
    return total_sec, total_keys


def q_today_db():
    conn = db_conn()
    cur = conn.cursor()
    today = datetime.now().strftime("%Y-%m-%d")
    sec = cur.execute(
        "SELECT COALESCE(SUM(duration_seconds),0) FROM sessions WHERE substr(start_time,1,10)=?",
        (today,)).fetchone()[0]
    keys = cur.execute(
        "SELECT COALESCE(SUM(key_count),0) FROM minute_stats WHERE substr(minute,1,10)=?",
        (today,)).fetchone()[0]
    conn.close()
    return sec, keys


def q_daily(days=7):
    conn = db_conn()
    cur = conn.cursor()
    rows = cur.execute(
        "SELECT substr(start_time,1,10) d, SUM(duration_seconds) s FROM sessions GROUP BY d").fetchall()
    keyrows = cur.execute(
        "SELECT substr(minute,1,10) d, SUM(key_count) k FROM minute_stats GROUP BY d").fetchall()
    conn.close()
    sec_map = {r[0]: r[1] or 0 for r in rows}
    key_map = {r[0]: r[1] or 0 for r in keyrows}
    result = []
    for i in range(days - 1, -1, -1):
        d = (datetime.now() - timedelta(days=i)).strftime("%Y-%m-%d")
        result.append((d, sec_map.get(d, 0), key_map.get(d, 0)))
    return result


def q_top_keys(limit=15):
    conn = db_conn()
    rows = conn.execute(
        "SELECT key_name, SUM(count) c FROM key_counts GROUP BY key_name ORDER BY c DESC LIMIT ?",
        (limit,)).fetchall()
    conn.close()
    return rows


def q_apps(limit=12):
    conn = db_conn()
    rows = conn.execute(
        "SELECT app_name, SUM(seconds) s FROM app_time GROUP BY app_name ORDER BY s DESC LIMIT ?",
        (limit,)).fetchall()
    conn.close()
    return rows


def q_sessions(limit=12):
    conn = db_conn()
    rows = conn.execute(
        """SELECT id, start_time, end_time, duration_seconds FROM sessions
           ORDER BY id DESC LIMIT ?""", (limit,)).fetchall()
    conn.close()
    return rows


def q_devices():
    conn = db_conn()
    rows = conn.execute(
        """SELECT device, SUM(count) c FROM device_counts
           GROUP BY device ORDER BY c DESC""").fetchall()
    conn.close()
    return rows


# ---------------- 界面 ----------------

def card(parent, **kw):
    return ctk.CTkFrame(parent, fg_color=CARD, corner_radius=16, **kw)


class App(ctk.CTk):
    def __init__(self, recorder, smoke=False):
        super().__init__()
        self.recorder = recorder
        self.smoke = smoke
        self.pages = {}
        self.nav_buttons = {}
        self.active = None

        ctk.set_appearance_mode("dark")
        self.title("键盘一生 · Keyboard Life")
        w, h = 900, 580
        self.tk.call("wm", "geometry", self._w, f"{w}x{h}")
        self.tk.call("wm", "minsize", self._w, 780, 500)
        self.configure(fg_color=BG)
        if os.path.exists(ICON_PATH):
            try:
                self.iconbitmap(ICON_PATH)
            except Exception:
                pass

        self.grid_columnconfigure(0, weight=0)
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)

        self._build_sidebar()
        self._build_pages()
        self.show("概览")
        self._live_loop()
        self._pulse_loop()
        self.after(60, self._dark_titlebar)
        self.after(250, self._enforce_size)
        self.after(1600, self._enforce_size)
        self.protocol("WM_DELETE_WINDOW", self.on_close)

    def _enforce_size(self):
        try:
            self.tk.call("wm", "geometry", self._w, "900x580")
        except Exception:
            pass

    def _dark_titlebar(self):
        try:
            hwnd = ctypes.windll.user32.GetAncestor(self.winfo_id(), 2)
            for attr in (20, 19):
                ctypes.windll.dwmapi.DwmSetWindowAttribute(
                    hwnd, attr, ctypes.byref(ctypes.c_int(1)), 4)
        except Exception:
            pass

    # ---- 侧边栏 ----
    def _build_sidebar(self):
        side = ctk.CTkFrame(self, fg_color=SIDEBAR, corner_radius=0, width=196)
        side.grid(row=0, column=0, sticky="ns")
        side.grid_propagate(False)

        logo = ctk.CTkFrame(side, fg_color="transparent")
        logo.pack(fill="x", padx=20, pady=(26, 6))
        ctk.CTkLabel(logo, text="⌨", font=ctk.CTkFont(FONT, 26, "bold"),
                     text_color=ACCENT).pack(side="left")
        ctk.CTkLabel(logo, text="键盘一生", font=ctk.CTkFont(FONT, 19, "bold"),
                     text_color=TEXT).pack(side="left", padx=(8, 0))
        ctk.CTkLabel(side, text="Keyboard Life", font=ctk.CTkFont(FONT, 11),
                     text_color=MUTED).pack(anchor="w", padx=24, pady=(0, 22))

        items = ["概览", "按键", "软件与游戏", "记录", "设置"]
        for name in items:
            btn = ctk.CTkButton(
                side, text=f"    {name}", anchor="w", height=42,
                corner_radius=10, fg_color="transparent", hover_color=CARD2,
                text_color=MUTED, font=ctk.CTkFont(FONT, 14),
                command=lambda n=name: self.show(n))
            btn.pack(fill="x", padx=14, pady=3)
            self.nav_buttons[name] = btn

        spacer = ctk.CTkFrame(side, fg_color="transparent")
        spacer.pack(fill="both", expand=True)

        self.pause_btn = ctk.CTkButton(
            side, text="⏸  暂停记录", height=40, corner_radius=10,
            fg_color=CARD, hover_color=CARD2, text_color=TEXT,
            font=ctk.CTkFont(FONT, 13), command=self.toggle_pause)
        self.pause_btn.pack(fill="x", padx=16, pady=(0, 8))

        ctk.CTkLabel(side, text="数据只保存在本机\n不记录任何输入内容",
                     font=ctk.CTkFont(FONT, 10), text_color="#5C6675",
                     justify="left").pack(anchor="w", padx=20, pady=(0, 20))

    # ---- 页面 ----
    def _build_pages(self):
        container = ctk.CTkFrame(self, fg_color=BG, corner_radius=0)
        container.grid(row=0, column=1, sticky="nsew", padx=(18, 18), pady=(16, 10))
        container.grid_columnconfigure(0, weight=1)
        container.grid_rowconfigure(0, weight=1)
        self.container = container

        for name, builder in [("概览", self._page_overview), ("按键", self._page_keys),
                              ("软件与游戏", self._page_apps), ("记录", self._page_records),
                              ("设置", self._page_settings)]:
            frame = ctk.CTkFrame(container, fg_color=BG, corner_radius=0)
            frame.place(x=0, y=0, relwidth=1, relheight=1)
            builder(frame)
            self.pages[name] = frame
        self.transition_mask = ctk.CTkFrame(container, fg_color=BG, corner_radius=0)
        self._wipe_token = 0

    def show(self, name):
        prev = getattr(self, "active", None)
        for n, f in self.pages.items():
            if n == name:
                f.tkraise()
            else:
                f.lower()
        self.active = name
        for n, btn in self.nav_buttons.items():
            if n == name:
                btn.configure(fg_color=CARD2, text_color=TEXT)
            else:
                btn.configure(fg_color="transparent", text_color=MUTED)
        if prev != name:
            self._wipe()
        if name in ("概览", "按键", "软件与游戏", "记录"):
            self.refresh_data()
        if name == "设置" and hasattr(self, "device_box"):
            self._fill_devices()

    def _wipe(self):
        """切换页面时的横向擦除过渡，约 200ms"""
        self._wipe_token += 1
        token = self._wipe_token
        mask = self.transition_mask
        mask.place(x=0, y=0, relwidth=1, relheight=1)
        mask.lift()

        def step(i):
            if token != self._wipe_token:
                return
            total = 12
            if i >= total:
                mask.place_forget()
                return
            t = i / total
            p = (1 - t) ** 3  # ease-out cubic: 遮罩从满宽收到 0
            mask.place_configure(relwidth=max(0.001, p))
            self.after(16, lambda: step(i + 1))

        step(0)

    def header(self, parent, title, subtitle=""):
        bar = ctk.CTkFrame(parent, fg_color="transparent")
        bar.pack(fill="x", pady=(2, 14))
        left = ctk.CTkFrame(bar, fg_color="transparent")
        left.pack(side="left")
        ctk.CTkLabel(left, text=title, font=ctk.CTkFont(FONT, 19, "bold"),
                     text_color=TEXT).pack(anchor="w")
        if subtitle:
            ctk.CTkLabel(left, text=subtitle, font=ctk.CTkFont(FONT, 11),
                         text_color=MUTED).pack(anchor="w", pady=(2, 0))
        pill = ctk.CTkFrame(bar, fg_color=CARD, corner_radius=14)
        pill.pack(side="right")
        pill_label = ctk.CTkLabel(pill, text="● 记录中", font=ctk.CTkFont(FONT, 12),
                                  text_color=GREEN)
        pill_label.pack(padx=12, pady=5)
        if title == "概览":
            self.status_pill = pill_label

    # ---- 概览 ----
    def _page_overview(self, parent):
        self.header(parent, "概览", "你和这把键盘一起走过的路")

        stats = ctk.CTkFrame(parent, fg_color="transparent")
        stats.pack(fill="x")
        for i in range(2):
            stats.grid_columnconfigure(i, weight=1, uniform="s")
        self.card_total = self._stat_card(stats, 0, 0, "累计陪伴", "0 小时", ACCENT)
        self.card_today = self._stat_card(stats, 0, 1, "今日陪伴", "0 分", GREEN)
        self.card_keys = self._stat_card(stats, 1, 0, "累计按键", "0", BLUE)
        self.card_rate = self._stat_card(stats, 1, 1, "当前手速", "0 次/分", "#C08BFF")
        self._last_keys = 0

        pulse_card = card(parent)
        pulse_card.pack(fill="x", pady=(12, 0))
        phead = ctk.CTkFrame(pulse_card, fg_color="transparent")
        phead.pack(fill="x", padx=20, pady=(10, 0))
        ctk.CTkLabel(phead, text="键盘脉冲", font=ctk.CTkFont(FONT, 12, "bold"),
                     text_color=TEXT).pack(side="left")
        ctk.CTkLabel(phead, text="最近按下的键", font=ctk.CTkFont(FONT, 10),
                     text_color=MUTED).pack(side="right")
        self.pulse_canvas = Canvas(pulse_card, bg=CARD, highlightthickness=0, height=40)
        self.pulse_canvas.pack(fill="x", padx=14, pady=(2, 8))

        chart_card = card(parent)
        chart_card.pack(fill="both", expand=True, pady=(10, 12))
        head = ctk.CTkFrame(chart_card, fg_color="transparent")
        head.pack(fill="x", padx=20, pady=(16, 0))
        ctk.CTkLabel(head, text="近 7 天陪伴时长", font=ctk.CTkFont(FONT, 14, "bold"),
                     text_color=TEXT).pack(side="left")
        self.chart_note = ctk.CTkLabel(head, text="", font=ctk.CTkFont(FONT, 11),
                                       text_color=MUTED)
        self.chart_note.pack(side="right")
        self.chart_canvas = Canvas(chart_card, bg=CARD, highlightthickness=0, height=150)
        self.chart_canvas.pack(fill="both", expand=True, padx=12, pady=(6, 14))
        self.chart_canvas.bind("<Configure>", lambda e: self.draw_chart())

        foot = ctk.CTkFrame(parent, fg_color="transparent")
        foot.pack(fill="x", pady=(0, 2))
        self.now_app = ctk.CTkLabel(foot, text="当前窗口：—", font=ctk.CTkFont(FONT, 11),
                                    text_color=MUTED)
        self.now_app.pack(side="left")
        self.now_idle = ctk.CTkLabel(foot, text="状态：活跃", font=ctk.CTkFont(FONT, 11),
                                     text_color=GREEN)
        self.now_idle.pack(side="right")
        self.now_today = ctk.CTkLabel(foot, text="今日按键：0", font=ctk.CTkFont(FONT, 11),
                                      text_color=MUTED)
        self.now_today.pack(side="right", padx=16)

    def _stat_card(self, parent, row, col, title, value, color):
        c = card(parent)
        c.grid(row=row, column=col, sticky="nsew",
               padx=(0 if col == 0 else 8, 0), pady=(0 if row == 0 else 8, 0))
        c.grid_propagate(False)
        c.configure(height=82)
        ctk.CTkLabel(c, text=title, font=ctk.CTkFont(FONT, 11),
                     text_color=MUTED).pack(anchor="w", padx=16, pady=(12, 1))
        value_label = ctk.CTkLabel(c, text=value, font=ctk.CTkFont(FONT, 15, "bold"),
                                   text_color=color)
        value_label.pack(anchor="w", padx=16)
        return value_label

    # ---- 按键 ----
    def _page_keys(self, parent):
        self.header(parent, "按键", "哪些键陪你上过最多的战场")
        wrap = card(parent)
        wrap.pack(fill="both", expand=True)
        self.device_row = ctk.CTkFrame(wrap, fg_color="transparent")
        self.device_row.pack(fill="x", padx=14, pady=(14, 0))
        ctk.CTkLabel(wrap, text="按键使用排行", font=ctk.CTkFont(FONT, 14, "bold"),
                     text_color=TEXT).pack(anchor="w", padx=20, pady=(12, 8))
        self.keys_box = ctk.CTkScrollableFrame(wrap, fg_color="transparent")
        self.keys_box.pack(fill="both", expand=True, padx=10, pady=(0, 12))

    def _fill_device_row(self):
        for w in self.device_row.winfo_children():
            w.destroy()
        items = detect_keyboards()
        rows = q_devices()
        if not items and not rows:
            ctk.CTkLabel(self.device_row, text="尚未识别到键盘，按几下键盘试试",
                         font=ctk.CTkFont(FONT, 11), text_color=MUTED).pack(anchor="w")
            return
        total = sum(r[1] for r in rows) or 1
        shown = set()
        for item in items[:3]:
            label = item["label"]
            short = label.split("（")[0]
            vid = ""
            m = re.search(r"USB ([0-9A-F]{4}):", label)
            if m:
                vid = m.group(1)
            cnt = 0
            for dev, c in rows:
                if vid and vid in (dev or "").upper():
                    cnt += c
            chip = ctk.CTkFrame(self.device_row, fg_color=CARD2, corner_radius=10)
            chip.pack(side="left", padx=(0, 8), pady=2)
            hot = item["wooting"]
            ctk.CTkLabel(chip, text=short, font=ctk.CTkFont(FONT, 11),
                         text_color=ACCENT if hot else TEXT).pack(anchor="w", padx=12, pady=(8, 0))
            ctk.CTkLabel(chip, text=(f"{int(cnt):,} 次 · {cnt / total * 100:.0f}%" if cnt else "已连接 · 还没按过"),
                         font=ctk.CTkFont(FONT, 10), text_color=MUTED).pack(anchor="w", padx=12, pady=(0, 8))
            shown.add(vid)
        for dev, cnt in rows[:4]:
            if any(v and v in (dev or "").upper() for v in shown):
                continue
            chip = ctk.CTkFrame(self.device_row, fg_color=CARD2, corner_radius=10)
            chip.pack(side="left", padx=(0, 8), pady=2)
            ctk.CTkLabel(chip, text=dev, font=ctk.CTkFont(FONT, 11),
                         text_color=TEXT).pack(anchor="w", padx=12, pady=(8, 0))
            ctk.CTkLabel(chip, text=f"{int(cnt):,} 次 · {cnt / total * 100:.0f}%",
                         font=ctk.CTkFont(FONT, 10), text_color=MUTED).pack(anchor="w", padx=12, pady=(0, 8))

    # ---- 软件与游戏 ----
    def _page_apps(self, parent):
        self.header(parent, "软件与游戏", "时间都花在了哪里")
        wrap = card(parent)
        wrap.pack(fill="both", expand=True)
        ctk.CTkLabel(wrap, text="使用时长排行", font=ctk.CTkFont(FONT, 14, "bold"),
                     text_color=TEXT).pack(anchor="w", padx=20, pady=(16, 10))
        self.apps_box = ctk.CTkScrollableFrame(wrap, fg_color="transparent")
        self.apps_box.pack(fill="both", expand=True, padx=10, pady=(0, 12))

    # ---- 记录 ----
    def _page_records(self, parent):
        self.header(parent, "记录", "每一次启动都算一段旅程")
        wrap = card(parent)
        wrap.pack(fill="both", expand=True)
        self.records_box = ctk.CTkScrollableFrame(wrap, fg_color="transparent")
        self.records_box.pack(fill="both", expand=True, padx=12, pady=14)

    # ---- 设置 ----
    def _page_settings(self, parent):
        self.header(parent, "设置", "偏好与数据")
        wrap = card(parent)
        wrap.pack(fill="x")

        row = ctk.CTkFrame(wrap, fg_color="transparent")
        row.pack(fill="x", padx=20, pady=16)
        left = ctk.CTkFrame(row, fg_color="transparent")
        left.pack(side="left")
        ctk.CTkLabel(left, text="开机自动记录", font=ctk.CTkFont(FONT, 14),
                     text_color=TEXT).pack(anchor="w")
        ctk.CTkLabel(left, text="登录 Windows 后自动在后台运行", font=ctk.CTkFont(FONT, 11),
                     text_color=MUTED).pack(anchor="w")
        self.autostart_switch = ctk.CTkSwitch(row, text="", command=self.toggle_autostart,
                                              progress_color=ACCENT)
        self.autostart_switch.pack(side="right")
        if self._autostart_enabled():
            self.autostart_switch.select()

        row2 = ctk.CTkFrame(wrap, fg_color="transparent")
        row2.pack(fill="x", padx=20, pady=(0, 18))
        ctk.CTkButton(row2, text="打开数据文件夹", width=140, height=36,
                      fg_color=CARD2, hover_color=LINE, text_color=TEXT,
                      font=ctk.CTkFont(FONT, 12),
                      command=lambda: os.startfile(BASE_DIR)).pack(side="left")
        ctk.CTkButton(row2, text="立即保存", width=110, height=36,
                      fg_color=CARD2, hover_color=LINE, text_color=TEXT,
                      font=ctk.CTkFont(FONT, 12),
                      command=self.save_now).pack(side="left", padx=10)

        about = card(parent)
        about.pack(fill="x", pady=(14, 0))
        ctk.CTkLabel(about, text="关于", font=ctk.CTkFont(FONT, 14, "bold"),
                     text_color=TEXT).pack(anchor="w", padx=20, pady=(16, 6))
        ctk.CTkLabel(about,
                     text=("键盘一生记录你使用键盘的时间、按键次数和软件使用时长。\n"
                           "所有数据存放在本机 keyboard_life.db，不上传、不读取输入内容。\n"
                           "通电时长按程序运行时间统计，无法读取键盘出厂前的历史。"),
                     font=ctk.CTkFont(FONT, 12), text_color=MUTED,
                     justify="left").pack(anchor="w", padx=20, pady=(0, 18))

        dev = card(parent)
        dev.pack(fill="x", pady=(14, 0))
        head = ctk.CTkFrame(dev, fg_color="transparent")
        head.pack(fill="x", padx=20, pady=(16, 6))
        ctk.CTkLabel(head, text="已连接的键盘", font=ctk.CTkFont(FONT, 14, "bold"),
                     text_color=TEXT).pack(side="left")
        ctk.CTkButton(head, text="刷新", width=62, height=28, fg_color=CARD2,
                      hover_color=LINE, text_color=MUTED,
                      font=ctk.CTkFont(FONT, 11),
                      command=lambda: self._fill_devices(True)).pack(side="right")
        self.device_box = ctk.CTkFrame(dev, fg_color="transparent")
        self.device_box.pack(fill="x", padx=20, pady=(0, 16))
        ctk.CTkLabel(self.device_box, text="打开本页时自动检测",
                     font=ctk.CTkFont(FONT, 11), text_color=MUTED).pack(anchor="w")

    def _fill_devices(self, force=False):
        for w in self.device_box.winfo_children():
            w.destroy()
        raw = getattr(self.recorder, "raw", None)
        ready = bool(raw and raw.ok)
        ctk.CTkLabel(self.device_box,
                     text=("按键归因：已开启，能区分是哪把键盘按的" if ready
                           else "按键归因：未开启，当前只统计总按键数"),
                     font=ctk.CTkFont(FONT, 10),
                     text_color=GREEN if ready else ACCENT).pack(anchor="w", pady=(0, 4))
        items = detect_keyboards()
        if not items:
            ctk.CTkLabel(self.device_box, text="未检测到键盘设备",
                         font=ctk.CTkFont(FONT, 11),
                         text_color=MUTED).pack(anchor="w")
            return
        for item in items:
            row = ctk.CTkFrame(self.device_box, fg_color="transparent")
            row.pack(fill="x", pady=2)
            color = ACCENT if item["wooting"] else GREEN
            ctk.CTkLabel(row, text="●", font=ctk.CTkFont(FONT, 11),
                         text_color=color).pack(side="left")
            ctk.CTkLabel(row, text=item["label"],
                         font=ctk.CTkFont(FONT, 12),
                         text_color=TEXT if item["wooting"] else MUTED
                         ).pack(side="left", padx=(6, 0))
            ctk.CTkLabel(row, text=item["type"] + " · 已连接",
                         font=ctk.CTkFont(FONT, 10),
                         text_color=MUTED).pack(side="right")

    # ---- 开关 ----
    def _autostart_enabled(self):
        try:
            key = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                 r"Software\Microsoft\Windows\CurrentVersion\Run")
            winreg.QueryValueEx(key, "KeyboardLife")
            winreg.CloseKey(key)
            return True
        except OSError:
            return False

    def toggle_autostart(self):
        try:
            key = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                 r"Software\Microsoft\Windows\CurrentVersion\Run", 0,
                                 winreg.KEY_SET_VALUE)
            if self.autostart_switch.get():
                pythonw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
                if getattr(sys, "frozen", False):
                    cmd = f'"{sys.executable}"'
                else:
                    cmd = f'"{pythonw}" "{os.path.abspath(__file__)}"'
                winreg.SetValueEx(key, "KeyboardLife", 0, winreg.REG_SZ, cmd)
            else:
                try:
                    winreg.DeleteValue(key, "KeyboardLife")
                except OSError:
                    pass
            winreg.CloseKey(key)
        except Exception:
            pass

    def save_now(self):
        try:
            self.recorder.save()
            self.refresh_data()
        except Exception:
            pass

    def toggle_pause(self):
        paused = not self.recorder.paused
        self.recorder.set_paused(paused)
        self.pause_btn.configure(text="▶  继续记录" if paused else "⏸  暂停记录")
        self.status_pill.configure(text="⏸ 已暂停" if paused else "● 记录中",
                                   text_color=MUTED if paused else GREEN)

    # ---- 刷新 ----
    def refresh_data(self):
        total_sec, total_keys = q_totals()
        today_db_sec, today_db_keys = q_today_db()
        snap = self.recorder.snapshot()

        self.card_total.configure(text=fmt_compact(total_sec + snap["session_seconds"]))
        self.card_today.configure(text=fmt_compact(today_db_sec + snap["session_seconds"]))
        self._animate_int(self.card_keys, self._last_keys,
                          int(total_keys + snap["today_keys_live"]))
        self._last_keys = int(total_keys + snap["today_keys_live"])
        self.card_rate.configure(text=f"{snap['key_rate']} 次/分")

        self.now_app.configure(text=f"当前窗口：{snap['current_app']}")
        self.now_today.configure(text=f"今日按键：{int(today_db_keys + snap['today_keys_live'])}")
        idle = snap["idle"]
        self.now_idle.configure(
            text="状态：空闲（不计时）" if idle >= IDLE_LIMIT else "状态：活跃",
            text_color=MUTED if idle >= IDLE_LIMIT else GREEN)

        if self.active == "概览":
            self.after(60, self.animate_chart)
        else:
            self.draw_chart()
        self.fill_keys()
        self.fill_apps()
        self.fill_records()

    def _animate_int(self, label, start, end, suffix=""):
        """数字滚动动画，约 320ms"""
        if start == end:
            label.configure(text=f"{end:,}{suffix}")
            return
        token = getattr(self, "_num_token", 0) + 1
        self._num_token = token
        t0 = time.time()
        dur = 0.32

        def step():
            if token != self._num_token:
                return
            t = min(1.0, (time.time() - t0) / dur)
            ease = 1 - (1 - t) ** 3
            value = int(start + (end - start) * ease)
            label.configure(text=f"{value:,}{suffix}")
            if t < 1.0:
                self.after(16, step)

        step()

    def draw_chart(self, progress=1.0):
        c = self.chart_canvas
        c.delete("all")
        data = q_daily(7)
        w = max(c.winfo_width(), 400)
        h = max(c.winfo_height(), 180)
        pad_l, pad_r, pad_b, pad_t = 22, 22, 34, 26
        maxv = max([d[1] for d in data] + [1800])
        bw = (w - pad_l - pad_r) / 7
        bar_w = min(46, bw * 0.52)
        for i, (day, sec, keys) in enumerate(data):
            x = pad_l + i * bw + bw / 2
            bh = (h - pad_b - pad_t) * (sec / maxv) * max(0.02, progress) if maxv else 0
            if sec > 0:
                bh = max(3, bh)
            y0 = h - pad_b - bh
            y1 = h - pad_b
            color = ACCENT if i == len(data) - 1 else "#333C4A"
            c.create_rectangle(x - bar_w / 2, y0, x + bar_w / 2, y1,
                               fill=color, outline="")
            if sec > 0 and progress >= 0.35 and bh > 24:
                c.create_text(x, y0 - 10, text=fmt_duration(sec, short=True),
                              fill=TEXT if i == len(data) - 1 else MUTED,
                              font=(FONT, 9))
            label = day[5:].replace("-", "/")
            c.create_text(x, h - pad_b + 14, text=label, fill=MUTED, font=(FONT, 9))
        if sum(d[1] for d in data) < 60:
            c.create_text(w / 2, h / 2, text="还没有足够的数据，多用一会儿再来看看",
                          fill="#4C5665", font=(FONT, 12))
        self.chart_note.configure(text="单位：小时·分钟")

    def animate_chart(self):
        """柱状图从底部生长，约 350ms"""
        token = getattr(self, "_chart_token", 0) + 1
        self._chart_token = token
        t0 = time.time()
        dur = 0.35

        def step():
            if token != self._chart_token:
                return
            t = min(1.0, (time.time() - t0) / dur)
            ease = 1 - (1 - t) ** 3
            self.draw_chart(ease)
            if t < 1.0:
                self.after(16, step)

        step()

    def _draw_pulse(self):
        """把最近按键画成会淡出的光点，制造键盘脉搏感"""
        c = self.pulse_canvas
        try:
            events = self.recorder.snapshot()["events"]
        except Exception:
            events = []
        now = time.time()
        recent = [e for e in events if now - e[0] <= 3.2][-12:]
        c.delete("all")
        w = max(c.winfo_width(), 300)
        h = max(c.winfo_height(), 36)
        if not recent:
            c.create_text(w / 2, h / 2, text="敲几下键盘，这里会亮起来",
                          fill="#4C5665", font=(FONT, 10))
            return
        for idx, (ts, name) in enumerate(reversed(recent)):
            age = max(0.0, (now - ts) / 3.2)
            x = w - 24 - idx * 46
            y = h / 2
            if x < 16:
                break
            color = blend_hex(ACCENT, CARD, age * 0.85)
            if age < 0.35:
                r = 13 - age * 20
                c.create_oval(x - r, y - r, x + r, y + r,
                              outline=blend_hex(ACCENT, CARD, age * 0.6), width=1)
            c.create_text(x, y, text=name[:5], fill=color,
                          font=(FONT, 10, "bold"))

    def _pulse_loop(self):
        if self.active == "概览":
            self._draw_pulse()
        self.after(140, self._pulse_loop)

    def _row(self, parent, left_text, right_text, ratio, color, sub=""):
        row = ctk.CTkFrame(parent, fg_color=CARD2, corner_radius=10)
        row.pack(fill="x", pady=3, padx=8)
        top = ctk.CTkFrame(row, fg_color="transparent")
        top.pack(fill="x", padx=14, pady=(8, 2))
        ctk.CTkLabel(top, text=left_text, font=ctk.CTkFont(FONT, 12),
                     text_color=TEXT).pack(side="left")
        ctk.CTkLabel(top, text=right_text, font=ctk.CTkFont(FONT, 12),
                     text_color=MUTED).pack(side="right")
        bar = ctk.CTkProgressBar(row, height=6, corner_radius=3,
                                 fg_color="#2A323D", progress_color=color)
        bar.pack(fill="x", padx=14, pady=(0, 10))
        bar.set(min(1.0, max(0.02, ratio)))
        if sub:
            ctk.CTkLabel(row, text=sub, font=ctk.CTkFont(FONT, 10),
                         text_color="#5C6675").pack(anchor="w", padx=14, pady=(0, 8))

    def fill_keys(self):
        for w in self.keys_box.winfo_children():
            w.destroy()
        self._fill_device_row()
        rows = q_top_keys(15)
        if not rows:
            ctk.CTkLabel(self.keys_box, text="还没有按键数据", text_color=MUTED,
                         font=ctk.CTkFont(FONT, 12)).pack(pady=30)
            return
        maxc = rows[0][1] or 1
        _, db_total = q_totals()
        total = max(1, int(db_total + self.recorder.snapshot()["today_keys_live"]))
        for i, (name, count) in enumerate(rows):
            color = ACCENT if i == 0 else "#3E4757"
            self._row(self.keys_box, name, f"{int(count):,} 次",
                      count / maxc, color, f"占比 {count / total * 100:.1f}%")

    def fill_apps(self):
        for w in self.apps_box.winfo_children():
            w.destroy()
        rows = q_apps(12)
        rows = [(a, s) for a, s in rows if a not in ("unknown",) and s >= 20]
        if not rows:
            ctk.CTkLabel(self.apps_box, text="还没有足够的记录", text_color=MUTED,
                         font=ctk.CTkFont(FONT, 12)).pack(pady=30)
            return
        maxs = rows[0][1] or 1
        for i, (name, sec) in enumerate(rows):
            color = ACCENT if i == 0 else ("#4C9AFF" if i < 3 else "#3E4757")
            self._row(self.apps_box, name, fmt_duration(sec, short=True), sec / maxs, color)

    def fill_records(self):
        for w in self.records_box.winfo_children():
            w.destroy()
        rows = q_sessions(20)
        if not rows:
            ctk.CTkLabel(self.records_box, text="暂无记录", text_color=MUTED,
                         font=ctk.CTkFont(FONT, 12)).pack(pady=30)
            return
        for sid, start, end, dur in rows:
            row = ctk.CTkFrame(self.records_box, fg_color=CARD2, corner_radius=10)
            row.pack(fill="x", pady=3, padx=6)
            ctk.CTkLabel(row, text=f"#{sid}   {start}", font=ctk.CTkFont(FONT, 12),
                         text_color=TEXT).pack(side="left", padx=14, pady=10)
            ctk.CTkLabel(row, text=f"{fmt_duration(dur or 0, short=True)}",
                         font=ctk.CTkFont(FONT, 12), text_color=ACCENT).pack(side="right", padx=14)

    def _live_loop(self):
        snap = self.recorder.snapshot()
        if self.active == "概览":
            today_db_sec, _ = q_today_db()
            self.card_today.configure(text=fmt_compact(today_db_sec + snap["session_seconds"]))
            self.card_rate.configure(text=f"{snap['key_rate']} 次/分")
            total_sec, total_keys = q_totals()
            key_total = int(total_keys + snap["today_keys_live"])
            if key_total != self._last_keys:
                self._animate_int(self.card_keys, self._last_keys, key_total)
                self._last_keys = key_total
        if hasattr(self, "status_pill"):
            self._pill_on = not getattr(self, "_pill_on", True)
            self.status_pill.configure(
                text_color=GREEN if self._pill_on else "#2E7D5B")
        if self.smoke:
            return
        self.after(1000, self._live_loop)

    def on_close(self):
        self.recorder.stop()
        self.destroy()


def acquire_single_instance():
    """返回 True 表示拿到唯一实例锁；False 表示已有实例在运行"""
    try:
        kernel32 = ctypes.windll.kernel32
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL,
                                          wintypes.LPCWSTR]
        handle = kernel32.CreateMutexW(None, False, "KeyboardLife_SingleInstance")
        if not handle:
            return True
        return kernel32.GetLastError() != 183  # ERROR_ALREADY_EXISTS
    except Exception:
        return True


def main():
    smoke = "--smoke" in sys.argv
    if not smoke and not acquire_single_instance():
        try:
            ctypes.windll.user32.MessageBoxW(
                0, "键盘一生已经在运行了，不用重复打开。", "键盘一生", 0x40)
        except Exception:
            pass
        return
    ctk.set_widget_scaling(1.0)
    ctk.set_window_scaling(1.0)
    threading.Thread(
        target=lambda: (PNP_NAMES.update(load_pnp_keyboard_names()),
                        detect_keyboards()),
        daemon=True).start()
    recorder = Recorder()
    try:
        app = App(recorder, smoke=smoke)
    except Exception:
        import traceback
        traceback.print_exc()
        recorder.stop()
        raise
    if smoke:
        app.after(3500, app.on_close)
    app.mainloop()


if __name__ == "__main__":
    main()
