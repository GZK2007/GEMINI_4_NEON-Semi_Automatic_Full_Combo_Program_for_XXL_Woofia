#!/usr/bin/env python3
"""
XXL WOOFIA Rhythm Game Auto-Player (F / J)
- Pure Python standard library + Win32 API (ctypes), zero external dependencies.
- High-precision sub-millisecond timing via timeBeginPeriod(1) + perf_counter().
- Hardware scan-code SendInput for reliable game input.
- Global Q key trigger (works while the game window is focused).
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import json
import os
import sys
import time
from pathlib import Path

# ---------------------------------------------------------------------------
# Win32 API Setup (SendInput + GetAsyncKeyState + timeBeginPeriod)
# ---------------------------------------------------------------------------
user32 = ctypes.WinDLL("user32", use_last_error=True)
winmm = ctypes.WinDLL("winmm", use_last_error=True)

INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002
MAPVK_VK_TO_VSC = 0

VK_F = 0x46
VK_J = 0x4A
VK_Q = 0x51
VK_ESCAPE = 0x1B

KEY_TO_VK = {
    "F": VK_F,
    "J": VK_J,
}

ULONG_PTR = ctypes.c_uint64 if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_uint32


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("mi", MOUSEINPUT),
        ("ki", KEYBDINPUT),
        ("hi", HARDWAREINPUT),
    ]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [
        ("type", wintypes.DWORD),
        ("u", _INPUT_UNION),
    ]


user32.SendInput.argtypes = (wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int)
user32.SendInput.restype = wintypes.UINT
user32.MapVirtualKeyW.argtypes = (wintypes.UINT, wintypes.UINT)
user32.MapVirtualKeyW.restype = wintypes.UINT
user32.GetAsyncKeyState.argtypes = (ctypes.c_int,)
user32.GetAsyncKeyState.restype = ctypes.c_short


def is_key_down(vk: int) -> bool:
    return bool(user32.GetAsyncKeyState(vk) & 0x8000)


def send_keys(keys: list[str], down: bool) -> int:
    """Atomically press or release one or more keys using Win32 SendInput with scan codes."""
    if not keys:
        return 0
    arr = (INPUT * len(keys))()
    flags = 0 if down else KEYEVENTF_KEYUP
    for idx, k in enumerate(keys):
        vk = KEY_TO_VK[k]
        scan = user32.MapVirtualKeyW(vk, MAPVK_VK_TO_VSC)
        arr[idx].type = INPUT_KEYBOARD
        arr[idx].ki = KEYBDINPUT(
            wVk=vk,
            wScan=scan,
            dwFlags=flags,
            time=0,
            dwExtraInfo=0,
        )
    return int(user32.SendInput(len(keys), arr, ctypes.sizeof(INPUT)))


def release_all_keys() -> None:
    send_keys(["F", "J"], down=False)


def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Chart Loading & Action Schedule Compilation
# ---------------------------------------------------------------------------
IS_FROZEN = getattr(sys, "frozen", False)
BASE_DIR = Path(sys.executable).resolve().parent if IS_FROZEN else Path(__file__).resolve().parent
BUNDLE_DIR = Path(getattr(sys, "_MEIPASS", BASE_DIR)).resolve() if IS_FROZEN else BASE_DIR
CHARTS_DIR = BASE_DIR / "charts"
BUNDLED_CHARTS_DIR = BUNDLE_DIR / "charts"

TAP_HOLD_SEC = 0.035          # Hold duration for blue / yellow single taps (35 ms)
PURPLE_TAP_INTERVAL = 0.045   # Rapid tap period for purple notes (~22.2 taps/sec)
PURPLE_HOLD_SEC = 0.020       # Hold duration for each rapid tap in a purple note (20 ms)
PURPLE_TAIL_SAFETY = 0.120    # Stop purple taps at least 120 ms before next note on same lane


def load_available_charts() -> list[dict]:
    # In frozen (.exe) mode, load built-in charts first and allow external charts/ next to the .exe
    # to override or add new songs without rebuilding the executable.
    chart_files: dict[str, Path] = {}
    search_dirs = [BUNDLED_CHARTS_DIR]
    if CHARTS_DIR != BUNDLED_CHARTS_DIR:
        search_dirs.append(CHARTS_DIR)

    for directory in search_dirs:
        if not directory.exists():
            continue
        for p in sorted(directory.glob("*.json")):
            chart_files[p.name.lower()] = p

    charts = []
    for name in sorted(chart_files):
        p = chart_files[name]
        try:
            with open(p, "r", encoding="utf-8-sig") as f:
                data = json.load(f)
            data["_path"] = str(p)
            charts.append(data)
        except Exception as exc:
            print(f"[警告] 读取谱面失败 {p.name}: {exc}")
    return charts


def compile_schedule(
    chart: dict,
    offset_ms: float = 0.0,
    purple_interval_ms: float = 45.0,
) -> list[tuple[float, bool, list[str], str]]:
    """
    Convert high-level chart events into a time-sorted list of atomic key actions:
      (time_sec, is_down, keys_list, note_label)

    - First note(s) at t=0.0 ALWAYS stay at t=0.0 so pressing Q hits immediately.
    - Offset (ms) shifts all subsequent notes (t > 0) to compensate human Q-trigger reaction time if desired.
    - Guarantees no overlapping DOWN/UP conflict on the same key.
    """
    events = chart["events"]
    offset_sec = offset_ms / 1000.0
    p_interval = max(0.025, purple_interval_ms / 1000.0)
    p_hold = min(PURPLE_HOLD_SEC, p_interval * 0.45)

    # Precompute next event start time per lane for safe purple tail cutoff
    lane_events: dict[str, list[dict]] = {"F": [], "J": []}
    for ev in events:
        for k in ev["keys"]:
            lane_events[k].append(ev)

    next_start_map: dict[tuple[int, str], float] = {}
    for k, levs in lane_events.items():
        for i, ev in enumerate(levs):
            nxt = levs[i + 1]["t"] if i + 1 < len(levs) else 1e9
            next_start_map[(id(ev), k)] = nxt

    # Build raw per-key press intervals: (t_down, t_up, key, label)
    raw_presses: list[tuple[float, float, str, str]] = []
    for ev in events:
        t_base = float(ev["t"])
        # Keep the very first note(s) at exactly 0.0s; apply offset only to subsequent notes
        shift = 0.0 if t_base < 0.005 else offset_sec
        t_hit = max(0.0, t_base + shift)
        ntype = ev["type"]

        if ntype in ("blue", "yellow"):
            for k in ev["keys"]:
                nxt = next_start_map[(id(ev), k)] + offset_sec
                hold = min(TAP_HOLD_SEC, max(0.015, (nxt - t_hit) - 0.020))
                raw_presses.append((t_hit, t_hit + hold, k, ntype))
        elif ntype == "purple":
            t_end = float(ev["t_end"]) + shift
            for k in ev["keys"]:
                nxt = next_start_map[(id(ev), k)] + offset_sec
                safe_end = min(t_end, nxt - PURPLE_TAIL_SAFETY)
                t_cur = t_hit
                tap_idx = 0
                while t_cur <= safe_end + 1e-6:
                    lbl = "purple_head" if tap_idx == 0 else "purple_tap"
                    raw_presses.append((t_cur, t_cur + p_hold, k, lbl))
                    t_cur += p_interval
                    tap_idx += 1

    # Convert press intervals into individual (time, is_down, key, label) events
    raw_actions: list[tuple[float, int, str, str]] = []
    for t_down, t_up, k, lbl in raw_presses:
        raw_actions.append((t_down, 1, k, lbl))  # 1 = DOWN
        raw_actions.append((t_up, 0, k, lbl))    # 0 = UP

    # Sort by time; if UP and DOWN share same timestamp, process UP (0) before DOWN (1)
    raw_actions.sort(key=lambda x: (round(x[0], 6), x[1], x[2]))

    # Merge actions that happen at the same timestamp (within 0.8 ms) with the same direction (DOWN/UP)
    # so Yellow simultaneous notes fire in a SINGLE atomic SendInput call!
    merged: list[tuple[float, bool, list[str], str]] = []
    for t_act, is_down_int, k, lbl in raw_actions:
        is_down = bool(is_down_int)
        if (
            merged
            and abs(t_act - merged[-1][0]) < 0.0008
            and merged[-1][1] == is_down
            and k not in merged[-1][2]
        ):
            merged[-1][2].append(k)
        else:
            merged.append((t_act, is_down, [k], lbl))

    return merged


# ---------------------------------------------------------------------------
# High-Precision Playback Engine
# ---------------------------------------------------------------------------
def wait_until(target_t: float, abort_vk: int = VK_ESCAPE) -> bool:
    """
    Hybrid sleep + busy-wait until perf_counter() reaches target_t.
    Returns False if user pressed abort_vk (ESC), True otherwise.
    """
    while True:
        now = time.perf_counter()
        rem = target_t - now
        if rem <= 0.0:
            return True
        if is_key_down(abort_vk):
            return False
        if rem > 0.004:
            time.sleep(min(rem - 0.003, 0.015))
        elif rem > 0.0015:
            time.sleep(0.0005)
        # Final 1.5 ms: spin-wait for sub-0.1ms precision


def wait_for_q_trigger() -> bool:
    """
    Wait globally for Q key press (rising edge).
    Returns True when Q is pressed, False if ESC is pressed to cancel.
    """
    # Ensure Q and ESC are not already held from previous interaction
    while is_key_down(VK_Q) or is_key_down(VK_ESCAPE):
        time.sleep(0.005)

    while True:
        if is_key_down(VK_Q):
            return True
        if is_key_down(VK_ESCAPE):
            return False
        time.sleep(0.0005)


def play_chart(
    chart: dict,
    offset_ms: float = 0.0,
    purple_interval_ms: float = 45.0,
    dry_run: bool = False,
) -> None:
    schedule = compile_schedule(chart, offset_ms=offset_ms, purple_interval_ms=purple_interval_ms)
    if not schedule:
        print("[错误] 该曲目谱面为空！")
        return

    first_ev = chart["events"][0]
    counts = chart["counts"]
    print("\n" + "=" * 60)
    print(f"已选择曲目: {chart['song']}")
    print(
        f"谱面统计: 蓝键 F={counts['blue_F']} / J={counts['blue_J']} | "
        f"黄键(双押)={counts['yellow_FJ']} | "
        f"紫键(连打) F={counts['purple_F']} / J={counts['purple_J']} | "
        f"总计 {counts['total_events']} 个音符"
    )
    print(f"曲目时长: {chart['duration']:.2f} 秒 | 偏移校准: {offset_ms:+.1f} ms | 紫键连打间隔: {purple_interval_ms:.0f} ms")
    print(f"第一个音符: {' + '.join(first_ev['keys'])} ({first_ev['type']})")
    print("-" * 60)
    print("操作说明:")
    print("  1. 请切回游戏窗口 (XXL WOOFIA) 并开始该曲目。")
    print("  2. 当【第一个音符】到达打击点时，按下 【Q】 键 -> 程序立即按下第一个按键并接管全曲！")
    print("  3. 等待或演奏过程中随时按 【ESC】 键可立即停止。")
    print("=" * 60)
    print("等待按下 [Q] 键启动... (按 [ESC] 返回选歌)")

    winmm.timeBeginPeriod(1)
    aborted = False
    try:
        if not wait_for_q_trigger():
            print("\n[已取消] 返回选歌菜单。")
            return

        t0 = time.perf_counter()
        # Immediately fire t=0.0 action(s) without any print overhead first!
        idx = 0
        n_actions = len(schedule)
        while idx < n_actions and schedule[idx][0] <= 0.0001:
            _, is_down, keys, _ = schedule[idx]
            if not dry_run:
                send_keys(keys, down=is_down)
            idx += 1

        print(f"[启动!] 已触发第一个按键: {'+'.join(first_ev['keys'])} (总按键动作: {n_actions} 次，按 ESC 紧急停止)")

        last_progress_sec = -10
        duration = chart["duration"]

        while idx < n_actions:
            t_rel, is_down, keys, _ = schedule[idx]
            target_t = t0 + t_rel
            if not wait_until(target_t, abort_vk=VK_ESCAPE):
                aborted = True
                break
            if not dry_run:
                send_keys(keys, down=is_down)
            idx += 1

            # Lightweight progress update every 10 seconds (only when next action is > 30ms away)
            sec_int = int(t_rel)
            if sec_int >= last_progress_sec + 10 and (idx >= n_actions or schedule[idx][0] - t_rel > 0.030):
                last_progress_sec = sec_int
                pct = min(100.0, (t_rel / max(duration, 1e-6)) * 100.0)
                print(f"  演奏进度: {t_rel:6.1f}s / {duration:.1f}s ({pct:5.1f}%)")

    finally:
        if not dry_run:
            release_all_keys()
        winmm.timeEndPeriod(1)

    if aborted:
        print("\n[已停止] 检测到 ESC 键，已释放所有按键。")
    else:
        elapsed = time.perf_counter() - t0
        print(f"\n[演奏完成!] {chart['song']} 全部音符已按完 (耗时 {elapsed:.2f}s)。")


# ---------------------------------------------------------------------------
# Interactive CLI Menu
# ---------------------------------------------------------------------------
def main() -> None:
    try:
        ctypes.windll.kernel32.SetConsoleTitleW("XXL WOOFIA 音游自动按键程序 (F / J)")
    except Exception:
        pass

    print("=" * 60)
    print("       XXL WOOFIA 音游自动按键程序 (F / J)")
    print("=" * 60)
    if not is_admin():
        print("[提示] 当前未以管理员权限运行。若游戏窗口以管理员身份运行导致按键无反应，")
        if IS_FROZEN:
            print("       请右键本程序「以管理员身份运行」。")
        else:
            print("       请右键以管理员身份运行本程序或 start.bat。")

    charts = load_available_charts()
    if not charts:
        print(f"\n[错误] 在 {CHARTS_DIR} 未找到任何谱面 JSON 文件！")
        print("请先运行 tools\\build_charts.py 从 MUSICS 文件夹生成谱面。")
        input("按回车键退出...")
        return

    offset_ms = 0.0
    purple_interval_ms = 45.0

    while True:
        print("\n请选择要演奏的歌曲:")
        for i, ch in enumerate(charts, 1):
            c = ch["counts"]
            print(
                f"  [{i}] {ch['song']}  "
                f"(时长 {ch['duration']:.1f}s, 共 {c['total_events']} 个音符, "
                f"首键: {'+'.join(ch['events'][0]['keys'])})"
            )
        print(f"  [O] 调整全局偏移 (当前: {offset_ms:+.1f} ms，正数延后/负数提前)")
        print(f"  [P] 调整紫键连打间隔 (当前: {purple_interval_ms:.0f} ms)")
        print("  [0] 退出程序")

        try:
            choice = input("\n请问是哪首歌？(输入编号或歌名): ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\n已退出。")
            break

        if not choice or choice == "0" or choice.lower() in ("q", "exit", "quit"):
            print("再见！")
            break

        if choice.lower() == "o":
            val = input(f"请输入新的偏移毫秒数 (当前 {offset_ms:+.1f}, 例如 -15 或 +10): ").strip()
            try:
                offset_ms = float(val)
                print(f"已设置全局偏移为 {offset_ms:+.1f} ms。")
            except ValueError:
                print("输入无效，未修改。")
            continue

        if choice.lower() == "p":
            val = input(f"请输入新的紫键连打间隔毫秒数 (当前 {purple_interval_ms:.0f}, 建议 35~60): ").strip()
            try:
                v = float(val)
                if 25.0 <= v <= 120.0:
                    purple_interval_ms = v
                    print(f"已设置紫键连打间隔为 {purple_interval_ms:.0f} ms。")
                else:
                    print("超出安全范围 (25~120 ms)，未修改。")
            except ValueError:
                print("输入无效，未修改。")
            continue

        selected = None
        if choice.isdigit():
            idx = int(choice) - 1
            if 0 <= idx < len(charts):
                selected = charts[idx]
        else:
            for ch in charts:
                if ch["song"].lower() == choice.lower():
                    selected = ch
                    break

        if selected is None:
            print(f"[提示] 未找到曲目 '{choice}'，请重新输入编号或歌名。")
            continue

        play_chart(selected, offset_ms=offset_ms, purple_interval_ms=purple_interval_ms)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        import traceback
        traceback.print_exc()
        if IS_FROZEN:
            try:
                input("\n程序发生异常，按回车键退出...")
            except (EOFError, KeyboardInterrupt):
                pass
        sys.exit(1)
