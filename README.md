# XXL WOOFIA 音游自动按键程序（Linux 版）

基于 `MUSICS/` 目录下的录屏提取的高精度谱面（中位误差 `< 1.5 ms`），在用户按下 `Q` 键瞬间自动触发第一个按键并按谱面精确按下 `F` / `J` 键。

本目录为 Windows 项目的原生 Linux 对应版本，**主程序纯 Python 标准库零第三方依赖**，同时原生支持 **Wayland** 与 **X11** 桌面环境（兼容 Wine / Proton / Steam / Waydroid / 浏览器等运行方式）。

## 目录结构

- `auto_player.py`：Linux 主程序（纯 Python 标准库，内置 `uinput + evdev` 内核级后端与 `X11 + XTest` 双后端，零外部 Python 依赖，支持 Python 3.7+ 及 PyInstaller 打包运行）
- `start.sh`：Linux 一键启动脚本（自动探测 Python 3.7+ 环境，支持透传 CLI 参数并在异常时给出中文排查提示）
- `setup_permissions.sh`：Linux 一次性免 `sudo` 权限配置脚本（将当前用户加入 `input` 组并配置 `/dev/uinput` udev 规则，配置后 Wayland / X11 均无需 `sudo`）
- `build_linux_binary.sh`：使用 PyInstaller 打包独立单文件 Linux 可执行程序 `dist/XXL_WOOFIA_AutoPlayer` 的脚本
- `charts/`：已从录屏解析并校验完成的曲目谱面（`song1.json`、`song2.json`、`song3.json`）
- `tools/`：离线谱面解析与校验工具
  - `tools/video_reader.py`：Linux 视频解码器（自动按顺序选用 `ffmpeg/ffprobe` → `PyAV` → `OpenCV`）
  - `tools/build_charts.py`：从 `MUSICS/*.mp4` 提取高精度谱面并生成 `charts/*.json`
  - `tools/verify_player.py`：Linux ABI、谱面调度、双押原子性与定时器精度自动化校验脚本
- `MUSICS/`：曲目录屏文件
- `rule/`：音符按键规则说明图

## 双输入后端说明

`auto_player.py` 默认使用 `--backend auto` 自动选择最优输入后端：

1. **`uinput + evdev`（推荐，全桌面通用）**：
   - 通过 Linux 内核 `/dev/uinput` 创建虚拟 USB 键盘并注入硬件级 evdev 键码（`KEY_F=0x21`、`KEY_J=0x24`），双押黄键在同一 `SYN_REPORT` 帧内原子同步发送。
   - 通过 `/dev/input/event*` 全局监听物理键盘 `Q` 与 `ESC`，无视窗口焦点且不独占键盘。
   - **同时支持 Wayland（GNOME / KDE / Hyprland / Sway 等）与 X11**，对 Wine / Proton / Waydroid / 原生游戏均有效。
   - 需要 `/dev/uinput` 写权限与 `/dev/input/event*` 读权限（执行一次 `sudo ./setup_permissions.sh` 即可永久免 `sudo`，或临时用 `sudo ./start.sh`）。
2. **`X11 + XTest`（X11 免权限回退）**：
   - 通过 `ctypes` 直接调用系统 `libX11.so.6` 与 `libXtst.so.6`（`XQueryKeymap` + `XTestFakeKeyEvent`）。
   - 在 **X11 桌面** 下无需 `sudo` 或 `input` 组即可直接运行。

## 运行环境要求

- **操作系统**：主流 64 位 / 32 位 Linux 发行版（Ubuntu / Debian / Fedora / Arch / SteamOS 等）。
- **主程序运行**：**Python 3.7+**（纯标准库，无需 `pip install` 任何第三方包）。
  - 若使用 X11 后端，系统需有 `libX11.so.6` 与 `libXtst.so.6`（绝大多数桌面发行版自带，缺失时 Ubuntu/Debian 执行 `sudo apt install libxtst6`）。
- **谱面提取工具（仅新增歌曲时需要）**：`numpy` + `ffmpeg`（或 `av` / `opencv-python`）。

## 使用方法

### 1. 环境检测与权限配置（推荐首次执行）

先检查当前 Linux 环境与可用后端：

```bash
./start.sh --check
```

- 如果你使用 **Wayland 桌面**，或希望使用最稳定的内核级 `uinput + evdev` 后端：
  - **方式 A（推荐，一次性配置永久免 `sudo`）**：
    ```bash
    sudo ./setup_permissions.sh
    ```
    配置完成后**注销并重新登录桌面**即可生效（或当前终端临时执行 `newgrp input`）。
  - **方式 B（临时直接运行）**：
    ```bash
    sudo ./start.sh
    ```
- 如果你使用 **X11 桌面**，通常可直接运行 `./start.sh`（自动回退至 `X11 + XTest` 后端，无需 `sudo`）。

### 2. 启动并演奏

1. 启动程序：
   ```bash
   ./start.sh
   ```
   （也可直接运行 `python3 auto_player.py`，支持 `--backend auto|uinput|x11`、`--song 1`、`--offset -10`、`--purple-interval 45`、`--dry-run` 等参数）
2. 启动后按提示输入歌曲编号（`1` / `2` / `3`）或歌名（`song1` / `song2` / `song3`）。
3. 切回游戏窗口开始对应曲目，在**第一个音符到达打击点时按下 `Q` 键**，程序会立刻按下第一个按键并接管全曲：
   - **蓝色音符**：对应轨道单次点击 `F` 或 `J`
   - **黄色音符**：左右双轨原子同步同时按下 `F + J`
   - **紫色音符**：在音符头到达打击点起，至紫条结束期间高速连续点击对应轨道（默认每 `45 ms` 一次，菜单按 `P` 可调）
4. 等待或演奏期间随时按 **`ESC`** 可立即安全停止并释放所有按键。

## 偏移微调建议

- 如果发现全曲判定整体偏早（Early）或偏晚（Late）（例如按 `Q` 启动的人手反应延迟），可在主菜单输入 `O` 调整全局偏移毫秒数（正数延后、负数提前）。
- 仅在后续音符应用偏移，按下 `Q` 瞬间的第一个按键始终零延迟触发。

## 新增歌曲谱面

如日后往 `MUSICS/` 目录新增 `song4.mp4` 等同分辨率录屏，安装 `ffmpeg` 与 `numpy` 后运行：

```bash
# Ubuntu / Debian 示例
sudo apt install -y ffmpeg python3-numpy

python3 tools/build_charts.py
```

- **独立可执行文件扩展谱面**：无需重新打包，只需在 `XXL_WOOFIA_AutoPlayer` 同级目录新建 `charts/` 文件夹并放入新谱面 `.json`（兼容 UTF-8 与带 BOM 的 UTF-8），程序启动时会自动加载并覆盖同名内置谱面。

## 运行自动化校验

验证 Linux 内核结构常量、全部谱面编译结果、双押原子性、定时器精度与急停释键逻辑：

```bash
python3 tools/verify_player.py
```

## 自行打包 Linux 独立单文件可执行程序

如需在修改代码或新增内置谱面后生成免 Python 环境的独立单文件二进制，安装 PyInstaller 后执行：

```bash
pip install pyinstaller
./build_linux_binary.sh
```

或手动执行：

```bash
pyinstaller --noconfirm --clean --onefile --console --name "XXL_WOOFIA_AutoPlayer" --add-data "charts:charts" auto_player.py
```

生成的可执行文件位于 `dist/XXL_WOOFIA_AutoPlayer`。

## 常见问题

- **Wayland 下按 `Q` 没反应或游戏内收不到 `F` / `J`**：Wayland 默认禁止跨窗口全局监听与注入按键，因此必须使用 `uinput + evdev` 后端。请执行 `sudo ./setup_permissions.sh` 并注销重登，或使用 `sudo ./start.sh` 运行。
- **提示 `未找到 /dev/uinput`**：请先加载内核模块 `sudo modprobe uinput`（`setup_permissions.sh` 已自动配置开机加载）。
- **提示 `没有权限读取物理键盘设备 (/dev/input/event*)`**：当前用户尚未属于 `input` 组或修改用户组后尚未重新登录。请运行 `sudo ./setup_permissions.sh` 后注销重登（或当前终端运行 `newgrp input`）。
- **Wine / Proton / Steam 游戏内识别不到按键**：建议使用 `uinput + evdev` 后端（`--backend uinput`），虚拟 USB 键盘会被内核、桌面合成器与 Wine/Proton 完整识别为真实硬件键盘。
