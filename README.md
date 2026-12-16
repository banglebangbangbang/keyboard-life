# 键盘一生 · Keyboard Life

记录你和这把键盘一起走过的路：陪伴时长、按键次数、每把键盘的贡献、软件与游戏使用时间。

Windows 桌面程序（Python + CustomTkinter），深色界面，本地 SQLite 存储，**不联网、不记录任何输入内容**。

## 功能

- **概览**：累计陪伴、今日陪伴、累计按键、当前手速（次/分）、键盘脉冲光点、近 7 天陪伴柱状图
- **按键**：按键使用排行（前 15），按 VID/PID 聚合每把键盘的按键次数与占比
- **软件与游戏**：前台窗口进程使用时长排行
- **记录**：每次启动的会话记录（开始时间、时长）
- **设置**：开机自启（HKCU Run）、打开数据文件夹、立即保存、已连接键盘检测
- **暂停记录**：一键暂停/恢复计时与按键统计
- **空闲保护**：空闲超过 180 秒不计入陪伴时间
- **单实例**：重复打开会提示，避免双写数据库

## 数据采集

- `pynput` 全局键盘钩子：兜底统计总按键数
- Windows **Raw Input**（隐藏窗口 + `RIDEV_INPUTSINK`）：按设备归因真实硬件按键，通过 `VID_xxxx&PID_xxxx` 识别键盘
- `psutil` + `win32gui`：每 2 秒采样前台进程名
- 每 30 秒增量落盘到 `keyboard_life.db`（SQLite），退出时收尾 session
- 数据表：`sessions` / `key_counts` / `app_time` / `minute_stats` / `device_counts`

## 运行

```bash
pip install -r requirements.txt
python app.py
```

或双击打包好的 `键盘一生.exe`（由 PyInstaller 按 `键盘一生.spec` 生成）。

`启动记录.bat` 会用 `pythonw` 启动 `app.py`。

## 打包

```bash
pip install pyinstaller
pyinstaller --noconfirm 键盘一生.spec
```

`icon.ico` 为可选项：放到项目根目录会自动打包进 exe 和窗口图标，没有也不影响构建。

## 文件说明

| 文件 | 说明 |
|---|---|
| `app.py` | 当前主程序（GUI + 采集 + 统计） |
| `companion.py` | 早期控制台版（基础记录，仅作历史留存） |
| `report.py` | 命令行查看数据库统计 |
| `启动记录.bat` | 用 pythonw 启动 app.py |
| `键盘一生.spec` | PyInstaller 打包配置（相对路径，跨机器可用） |
| `requirements.txt` | Python 依赖 |

## 注意

- 数据库 `keyboard_life.db` 与打包产物 `键盘一生.exe` 不随仓库分发（含个人使用记录 / 属二进制产物），已写入 `.gitignore`
- 仅支持 Windows（依赖 Win32 API / Raw Input）
- 测试环境：Windows 11，Python 3.13，customtkinter 5.2.2
