# XXL WOOFIA 音游自动按键程序

基于 `MUSICS\` 目录下的录屏提取的高精度谱面（中位误差 `< 1.5 ms`），在用户按下 `Q` 键瞬间自动触发第一个按键并按谱面精确按下 `F` / `J` 键。

## 目录结构

- `auto_player.py`：主程序（纯 Python 标准库 + Win32 `SendInput` 硬件扫描码，零外部运行依赖）
- `start.bat`：Windows 一键启动脚本（若游戏以管理员权限运行，可右键本文件「以管理员身份运行」）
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

## 使用方法

1. 双击 `start.bat`，或在终端执行：
   ```powershell
   python E:\XXL_AUTO_AP_DEVELOP\auto_player.py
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
python E:\XXL_AUTO_AP_DEVELOP\tools\build_charts.py
```
