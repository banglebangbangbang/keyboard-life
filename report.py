"""查看键盘一生数据"""

import os
import sqlite3

DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "keyboard_life.db")
conn = sqlite3.connect(DB_PATH)
cur = conn.cursor()

total_seconds = cur.execute(
    "SELECT COALESCE(SUM(duration_seconds),0) FROM sessions"
).fetchone()[0]
total_keys = cur.execute(
    "SELECT COALESCE(SUM(count),0) FROM key_counts"
).fetchone()[0]

print("=" * 40)
print(f"累计陪伴：{total_seconds / 3600:.2f} 小时（{int(total_seconds)} 秒）")
print(f"累计按键：{total_keys} 次")
print("=" * 40)

print("\n【使用记录】")
for row in cur.execute(
    "SELECT id, start_time, end_time, ROUND(duration_seconds/60,1) FROM sessions ORDER BY id DESC LIMIT 20"
):
    print(f"#{row[0]}  {row[1]} → {row[2]}  {row[3]} 分钟")

print("\n【按键排行】")
for row in cur.execute(
    "SELECT key_name, SUM(count) AS c FROM key_counts GROUP BY key_name ORDER BY c DESC LIMIT 20"
):
    print(f"{row[0]:<14} {row[1]}")

print("\n【软件使用时长】")
for row in cur.execute(
    "SELECT app_name, SUM(seconds) AS s FROM app_time GROUP BY app_name ORDER BY s DESC LIMIT 20"
):
    print(f"{row[0]:<28} {row[1] / 3600:.2f} 小时")

print("\n【每分钟按键量（最近 30 条）】")
for row in cur.execute(
    "SELECT minute, key_count FROM minute_stats ORDER BY minute DESC LIMIT 30"
):
    print(f"{row[0]}  {row[1]} 次")

conn.close()
