# XXL Woofia 音游半自动全连程序

《XXL猛汉特区》活动“代班 北境特使——臀鼓之达人”曲目 1-3（Hard 模式）半自动 Full Combo（FC）程序。

基于 `MUSICS/` 目录下的录屏提取高精度谱面（中位误差 `< 1.5 ms`）：在第一个音符到达打击点时按下 `Q` 键，程序立即触发第一个按键，并按谱面精确自动按下 `F` / `J` 键完成全曲：

- **蓝色音符**：对应轨道单次点击 `F` 或 `J`
- **黄色音符**：左右双轨同时按下 `F + J`
- **紫色音符**：按紫条长度高速连打对应轨道

## 分支说明

本仓库使用三个分支分别存放项目总览与各平台版本：

| 分支 | 说明 |
| --- | --- |
| `main`（默认分支） | 项目总览：仅包含本 README，介绍项目与各平台分支 |
| `Windows_version` | Windows 原生版本：包含 `start.bat` 启动脚本、`tools/mf_reader.py` 录屏解析工具以及已打包的 `dist/XXL_WOOFIA_AutoPlayer.exe` 等 Windows 专属文件 |
| `Linux_version` | Linux 原生版本：主程序纯 Python 标准库零第三方依赖，内置 `uinput + evdev` 内核级与 `X11 + XTest` 双输入后端，原生支持 Wayland 与 X11 桌面环境；提供 `start.sh`、`setup_permissions.sh`、`build_linux_binary.sh` 等脚本 |

## 获取代码

三个分支共享同一 Git 仓库，克隆时用 `-b` 指定所需分支（推荐 `Windows_version` 或 `Linux_version`）：

```bash
# Windows 版本
git clone -b Windows_version https://github.com/GZK2007/GEMINI_4_NEON-Semi_Automatic_Full_Combo_Program_for_XXL_Woofia.git

# Linux 版本
git clone -b Linux_version https://github.com/GZK2007/GEMINI_4_NEON-Semi_Automatic_Full_Combo_Program_for_XXL_Woofia.git
```

已克隆的仓库可通过 `git switch <分支名>` 在三个分支间切换（例如 `git switch Linux_version`）。

> 注：`MUSICS/` 下的曲目录屏 `.mp4` 使用 Git LFS 存储，克隆前请先安装 Git LFS（`git lfs install`）。

各平台的详细运行说明、环境要求与使用方法请查看对应分支内的 `README.md`。
