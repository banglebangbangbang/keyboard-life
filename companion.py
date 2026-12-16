"""键盘一生 - 基础版
记录：运行时长、按键总数与各键次数、前台软件使用时长、每分钟按键量
数据保存在同目录的 keyboard_life.db（SQLite）
"""

import os
import time
import sqlite3
import threading
from datetime import datetime

try:
    import win32gui
    import win32process
except ImportError:
    win32gui = None
    win32process = None

from pynput import keyboard

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "keyboard_life.db")

FLUSH_INTERVAL = 30       # 每 30 秒落盘一次
FOREGROUND_INTERVAL = 2   # 每 2 秒采样一次前台窗口


def now_text():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def init_db():
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()

    cur.execute("""
        CREATE TABLE IF NOT EXISTS sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            start_time TEXT,
            end_time TEXT,
            duration_seconds REAL DEFAULT 0
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS key_counts (
            session_id INTEGER,
            key_name TEXT,
            count INTEGER DEFAULT 0,
            PRIMARY KEY (session_id, key_name)
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS app_time (
            session_id INTEGER,
            app_name TEXT,
            seconds REAL DEFAULT 0,
            PRIMARY KEY (session_id, app_name)
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS minute_stats (
            session_id INTEGER,
            minute TEXT,
            key_count INTEGER DEFAULT 0,
            PRIMARY KEY (session_id, minute)
        )
    """)
    conn.commit()
    return conn


def get_foreground_app():
    """返回当前前台进程名；非 Windows 环境返回 unknown。"""
    if win32gui is None:
        return "unknown"
    try:
        hwnd = win32gui.GetForegroundWindow()
        if not hwnd:
            return "unknown"
        _, pid = win32process.GetWindowThreadProcessId(hwnd)
        import psutil
        try:
            return psutil.Process(pid).name()
        except Exception:
            return f"pid:{pid}"
    except Exception:
        return "unknown"


class Companion:
    def __init__(self):
        self.conn = init_db()
        self.start_time = now_text()
        self.start_ts = time.time()
        self.session_id = self.create_session()

        self.key_buffer = {}
        self.app_seconds = {}
        self.minute_buffer = {}

        self.current_app = "unknown"
        self.app_since = time.time()
        self.running = True
        self.lock = threading.Lock()

    def create_session(self):
        cur = self.conn.cursor()
        cur.execute("INSERT INTO sessions(start_time) VALUES (?)", (self.start_time,))
        self.conn.commit()
        return cur.lastrowid

    def on_key_press(self, key):
        try:
            name = key.char
        except AttributeError:
            name = str(key)
        if not name:
            name = "unknown"
        with self.lock:
            self.key_buffer[name] = self.key_buffer.get(name, 0) + 1
            minute = datetime.now().strftime("%Y-%m-%d %H:%M")
            self.minute_buffer[minute] = self.minute_buffer.get(minute, 0) + 1

    def update_foreground(self):
        while self.running:
            new_app = get_foreground_app()
            ts = time.time()
            with self.lock:
                if new_app != self.current_app:
                    self.app_seconds[self.current_app] = (
                        self.app_seconds.get(self.current_app, 0) + (ts - self.app_since)
                    )
                    self.current_app = new_app
                    self.app_since = ts
            time.sleep(FOREGROUND_INTERVAL)

    def flush(self):
        while self.running:
            time.sleep(FLUSH_INTERVAL)
            self.save()

    def save(self):
        with self.lock:
            keys = dict(self.key_buffer)
            apps = dict(self.app_seconds)
            minutes = dict(self.minute_buffer)
            self.key_buffer.clear()
            self.app_seconds.clear()
            self.minute_buffer.clear()

        cur = self.conn.cursor()
        for key_name, count in keys.items():
            cur.execute("""
                INSERT INTO key_counts(session_id, key_name, count) VALUES (?, ?, ?)
                ON CONFLICT(session_id, key_name)
                DO UPDATE SET count = count + excluded.count
            """, (self.session_id, key_name, count))
        for app_name, seconds in apps.items():
            cur.execute("""
                INSERT INTO app_time(session_id, app_name, seconds) VALUES (?, ?, ?)
                ON CONFLICT(session_id, app_name)
                DO UPDATE SET seconds = seconds + excluded.seconds
            """, (self.session_id, app_name, seconds))
        for minute, count in minutes.items():
            cur.execute("""
                INSERT INTO minute_stats(session_id, minute, key_count) VALUES (?, ?, ?)
                ON CONFLICT(session_id, minute)
                DO UPDATE SET key_count = key_count + excluded.key_count
            """, (self.session_id, minute, count))
        self.conn.commit()

    def finish(self):
        self.running = False
        with self.lock:
            self.app_seconds[self.current_app] = (
                self.app_seconds.get(self.current_app, 0) + (time.time() - self.app_since)
            )
        duration = time.time() - self.start_ts
        self.save()
        cur = self.conn.cursor()
        cur.execute(
            "UPDATE sessions SET end_time = ?, duration_seconds = ? WHERE id = ?",
            (now_text(), duration, self.session_id),
        )
        self.conn.commit()
        self.conn.close()
        print(f"\n本次陪伴结束：{duration / 3600:.2f} 小时")
        print(f"数据已保存到 {DB_PATH}")

    def run(self):
        print("键盘伙伴已启动")
        print(f"开始时间：{self.start_time}")
        print("按 Ctrl+C 停止并保存\n")
        listener = keyboard.Listener(on_press=self.on_key_press)
        threading.Thread(target=self.update_foreground, daemon=True).start()
        threading.Thread(target=self.flush, daemon=True).start()
        listener.start()
        try:
            while self.running:
                time.sleep(1)
        except KeyboardInterrupt:
            print("\n正在保存……")
        finally:
            self.finish()


if __name__ == "__main__":
    Companion().run()
