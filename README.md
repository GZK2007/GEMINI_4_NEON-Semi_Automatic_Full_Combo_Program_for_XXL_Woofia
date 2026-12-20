# XXL WOOFIA 音游自动按键程序

基于 `MUSICS\` 目录下的录屏提取的高精度谱面（中位误差 `< 1.5 ms`），在用户按下 `Q` 键瞬间自动触发第一个按键并按谱面精确按下 `F` / `J` 键。

## 目录结构

- `dist/XXL_WOOFIA_AutoPlayer.exe`：Windows 独立单文件可执行程序（内置全部谱面，无需安装 Python，双击即可运行；同目录下放置 `charts/*.json` 可新增或覆盖谱面）
- `auto_player.py`：主程序（纯 Python 标准库 + Win32 `SendInput` 硬件扫描码，零外部运行依赖，支持 Python 3.7+ 及 PyInstaller 打包运行）
- `start.bat`：Windows 源码一键启动脚本（自动探测真实 Python 3.7+ 环境，跳过 Windows Store 占位程序并在异常时给出中文排查提示）
- `charts/`：已从录屏解析并校验完成的曲目谱面（`song1.json`、`song2.json`、`song3.json`）
- `tools/`：离线谱面解析工具（`build_charts.py`、`mf_reader.py`，新增录屏到 `MUSICS\` 后可重新运行解析）
- `MUSICS/`：曲目录屏文件
- `rule/`：音符按键规则说明图

## 从 GitHub 获取

本仓库使用 Git LFS 托管 `MUSICS/` 中的录屏文件，克隆前请先安装 Git LFS：

```powershell
git lfs install
git clone https://github.com/GZK2007/GEMINI_4_NEON-Semi_Automatic_Full_Combo_Program_for_XXL_Woofia.git
```

> 若仅需直接运行程序而不需要下载录屏素材，可直接获取 `dist/XXL_WOOFIA_AutoPlayer.exe` 单文件运行。

## 运行环境要求

- **独立 exe 版（推荐）**：64 位 Windows 10 / 11，**无需安装 Python**，直接双击 `dist/XXL_WOOFIA_AutoPlayer.exe` 即可使用。
- **源码运行版**：Windows 10 / 11 + **Python 3.7+**（推荐 3.9+，纯标准库零第三方依赖）。从 [python.org](https://www.python.org/downloads/) 安装时请务必勾选底部的 **`Add python.exe to PATH`**。

## 使用方法

1. 启动程序（任选一种方式；**若游戏以管理员权限运行导致按键无反应，请右键程序或 `start.bat` 选择「以管理员身份运行」**）：
   - **方式一（推荐，免装 Python）**：直接双击 `dist/XXL_WOOFIA_AutoPlayer.exe`（可单独复制到任意目录运行）。
   - **方式二（源码运行）**：解压整个项目后双击 `start.bat`，或在终端执行：
     ```powershell
     python auto_player.py
     ```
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

如日后往 `MUSICS\` 目录新增 `song4.mp4` 等同分辨率录屏，运行以下命令即可自动提取新谱面：
```powershell
python tools\build_charts.py
```

- **独立 exe 版扩展谱面**：无需重新打包，只需在 `XXL_WOOFIA_AutoPlayer.exe` 同级目录新建 `charts\` 文件夹并放入新谱面 `.json`（兼容 UTF-8 与带 BOM 的 UTF-8），程序启动时会自动加载并覆盖同名内置谱面。

## 自行重新打包 `.exe`

如需在修改代码或新增内置谱面后重新生成独立可执行文件，在干净的 Python 环境中安装 PyInstaller 后执行：

```powershell
pip install pyinstaller
pyinstaller --noconfirm --clean --onefile --console --name "XXL_WOOFIA_AutoPlayer" --add-data "charts;charts" auto_player.py
```

生成的可执行文件位于 `dist/XXL_WOOFIA_AutoPlayer.exe`。

## 常见问题

- **运行 `start.bat` 时没有进入菜单 / 提示未检测到 Python**：通常是电脑未安装 Python、安装时未勾选 `Add python.exe to PATH`，或命中了 Windows 自带的 Microsoft Store `python.exe` 应用执行别名。建议直接使用免装 Python 的 `dist/XXL_WOOFIA_AutoPlayer.exe`，或按 `start.bat` 中的中文提示安装/配置 Python 后重试。
- **双击压缩包内的 `start.bat` 提示找不到 `auto_player.py`**：请先将压缩包完整解压到本地文件夹再运行。
- **切回游戏后按 `Q` 没反应或游戏内无按键效果**：请右键 `XXL_WOOFIA_AutoPlayer.exe` 或 `start.bat`，选择「以管理员身份运行」。
