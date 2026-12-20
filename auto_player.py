#!/usr/bin/env python3
"""
XXL WOOFIA Rhythm Game Auto-Player (F / J) - Linux Edition
- Pure Python standard library (zero external Python dependencies, Python 3.7+).
- Dual native Linux input backends:
  1) Kernel uinput + evdev (/dev/uinput + /dev/input/event*):
     Works universally on Wayland (GNOME/KDE/Hyprland/Sway), X11, XWayland,
     Wine/Proton, Steam, Waydroid, and browsers. Delivers true kernel-atomic
     F+J simultaneous chords in a single SYN_REPORT frame.
  2) X11 + XTest (libX11.so.6 + libXtst.so.6 via ctypes):
     Works out-of-the-box on X11 sessions without root or udev setup.
- Sub-millisecond timing via time.perf_counter() + hybrid sleep/spin-wait.
- Global Q key trigger & ESC emergency stop (works while game window is focused).
"""

from __future__ import annotations

import argparse
import atexit
import ctypes
import errno
import fcntl
import glob
import json
import os
import re
import select
import signal
import struct
import sys
import termios
import time
from pathlib import Path
from typing import Optional

# ---------------------------------------------------------------------------
# Linux Kernel UAPI Constants (asm-generic/ioctl.h, input.h, uinput.h)
# ---------------------------------------------------------------------------
_IOC_NRBITS = 8
_IOC_TYPEBITS = 8
_IOC_SIZEBITS = 14
_IOC_DIRBITS = 2

_IOC_NRSHIFT = 0
_IOC_TYPESHIFT = _IOC_NRSHIFT + _IOC_NRBITS        # 8
_IOC_SIZESHIFT = _IOC_TYPESHIFT + _IOC_TYPEBITS    # 16
_IOC_DIRSHIFT = _IOC_SIZESHIFT + _IOC_SIZEBITS     # 30

_IOC_NONE = 0
_IOC_WRITE = 1
_IOC_READ = 2


def _IOC(direction: int, ioc_type: int, nr: int, size: int) -> int:
    return (
        (direction << _IOC_DIRSHIFT)
        | (ioc_type << _IOC_TYPESHIFT)
        | (nr << _IOC_NRSHIFT)
        | (size << _IOC_SIZESHIFT)
    )


def _IO(ioc_type: int, nr: int) -> int:
    return _IOC(_IOC_NONE, ioc_type, nr, 0)


def _IOR(ioc_type: int, nr: int, size: int) -> int:
    return _IOC(_IOC_READ, ioc_type, nr, size)


def _IOW(ioc_type: int, nr: int, size: int) -> int:
    return _IOC(_IOC_WRITE, ioc_type, nr, size)


# Event types & sync codes (<linux/input-event-codes.h>)
EV_SYN = 0x00
EV_KEY = 0x01
SYN_REPORT = 0x00

# Linux evdev keycodes (match AT/PS2 Set-1 hardware scan codes)
KEY_ESC = 1       # 0x01
KEY_Q = 16        # 0x10
KEY_F = 33        # 0x21
KEY_J = 36        # 0x24
KEY_MAX = 0x2FF
KEY_CNT = KEY_MAX + 1
KEY_BITMAP_BYTES = (KEY_CNT + 7) // 8  # 96 bytes

KEY_NAME_TO_EVDEV = {
    "F": KEY_F,
    "J": KEY_J,
    "Q": KEY_Q,
    "ESC": KEY_ESC,
}

# struct input_event: { struct timeval time (2 x native long); u16 type; u16 code; s32 value; }
# 24 bytes on 64-bit Linux (LP64), 16 bytes on 32-bit Linux (ILP32).
INPUT_EVENT_FMT = "llHHi"
INPUT_EVENT_SIZE = struct.calcsize(INPUT_EVENT_FMT)

# struct uinput_setup: { struct input_id (4 x u16); char name[80]; u32 ff_effects_max; } = 92 bytes
UINPUT_MAX_NAME_SIZE = 80
UINPUT_SETUP_FMT = "=HHHH80sI"
UINPUT_SETUP_SIZE = struct.calcsize(UINPUT_SETUP_FMT)  # 92 bytes
UINPUT_USER_DEV_FMT = "=80sHHHHI" + ("i" * 256)        # 1116 bytes (legacy kernels < 4.5)
BUS_USB = 0x03

UINPUT_IOCTL_BASE = ord("U")
UI_DEV_CREATE = _IO(UINPUT_IOCTL_BASE, 1)
UI_DEV_DESTROY = _IO(UINPUT_IOCTL_BASE, 2)
UI_DEV_SETUP = _IOW(UINPUT_IOCTL_BASE, 3, UINPUT_SETUP_SIZE)
UI_SET_EVBIT = _IOW(UINPUT_IOCTL_BASE, 100, 4)
UI_SET_KEYBIT = _IOW(UINPUT_IOCTL_BASE, 101, 4)

EVDEV_IOCTL_BASE = ord("E")


def EVIOCGNAME(length: int) -> int:
    return _IOC(_IOC_READ, EVDEV_IOCTL_BASE, 0x06, length)


def EVIOCGKEY(length: int) -> int:
    return _IOC(_IOC_READ, EVDEV_IOCTL_BASE, 0x18, length)


def EVIOCGBIT(ev_type: int, length: int) -> int:
    return _IOC(_IOC_READ, EVDEV_IOCTL_BASE, 0x20 + ev_type, length)


UINPUT_VIRTUAL_NAME = "XXL-WOOFIA-AutoPlayer"

# X11 KeySyms (<X11/keysymdef.h>) and XKB evdev+8 fallback keycodes
XK_F = 0x0066
XK_J = 0x006A
XK_Q = 0x0071
XK_ESCAPE = 0xFF1B

KEY_NAME_TO_X11 = {
    "F": (XK_F, KEY_F + 8),
    "J": (XK_J, KEY_J + 8),
    "Q": (XK_Q, KEY_Q + 8),
    "ESC": (XK_ESCAPE, KEY_ESC + 8),
}


# ---------------------------------------------------------------------------
# Environment & Permission Diagnostics
# ---------------------------------------------------------------------------
def detect_session_type() -> str:
    xdg = os.environ.get("XDG_SESSION_TYPE", "").strip().lower()
    if xdg in ("wayland", "x11"):
        return xdg
    if os.environ.get("WAYLAND_DISPLAY"):
        return "wayland"
    if os.environ.get("DISPLAY"):
        return "x11"
    return "headless"


def find_uinput_path() -> Optional[str]:
    for candidate in ("/dev/uinput", "/dev/input/uinput"):
        if os.path.exists(candidate):
            return candidate
    return None


def _bit_is_set(bitmap: bytearray | bytes, bit: int) -> bool:
    idx = bit // 8
    if idx >= len(bitmap):
        return False
    return bool(bitmap[idx] & (1 << (bit % 8)))


def _natural_event_sort_key(path: str) -> tuple[int, str]:
    m = re.search(r"event(\d+)$", path)
    return (int(m.group(1)) if m else 999999, path)


def _probe_evdev_keyboards() -> tuple[list[tuple[str, str]], list[str]]:
    """
    Probe /dev/input/event* for readable physical keyboard devices.
    Returns: (readable_keyboards [(path, name), ...], permission_denied_paths)
    """
    readable: list[tuple[str, str]] = []
    denied: list[str] = []
    for path in sorted(glob.glob("/dev/input/event*"), key=_natural_event_sort_key):
        fd = -1
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
            name_buf = bytearray(256)
            try:
                fcntl.ioctl(fd, EVIOCGNAME(len(name_buf)), name_buf)
                dev_name = bytes(name_buf).split(b"\x00", 1)[0].decode("utf-8", errors="replace")
            except OSError:
                dev_name = path

            if dev_name == UINPUT_VIRTUAL_NAME:
                continue

            ev_bits = bytearray(8)
            fcntl.ioctl(fd, EVIOCGBIT(0, len(ev_bits)), ev_bits)
            if not _bit_is_set(ev_bits, EV_KEY):
                continue

            key_bits = bytearray(KEY_BITMAP_BYTES)
            fcntl.ioctl(fd, EVIOCGBIT(EV_KEY, len(key_bits)), key_bits)
            # Verify this device supports standard keyboard keys (ESC, Q, F, J)
            if (
                _bit_is_set(key_bits, KEY_ESC)
                and _bit_is_set(key_bits, KEY_Q)
                and _bit_is_set(key_bits, KEY_F)
                and _bit_is_set(key_bits, KEY_J)
            ):
                readable.append((path, dev_name))
        except PermissionError:
            denied.append(path)
        except OSError:
            continue
        finally:
            if fd >= 0:
                try:
                    os.close(fd)
                except OSError:
                    pass
    return readable, denied


def inspect_environment() -> dict:
    session = detect_session_type()
    uinput_path = find_uinput_path()
    uinput_rw = bool(uinput_path and os.access(uinput_path, os.R_OK | os.W_OK))
    # Some udev rules grant write-only (0220) or rw (0660); O_WRONLY is sufficient for uinput!
    if uinput_path and not uinput_rw:
        uinput_rw = os.access(uinput_path, os.W_OK)

    keyboards, denied_events = _probe_evdev_keyboards()

    x11_available = False
    x11_reason = ""
    if not os.environ.get("DISPLAY"):
        x11_reason = "DISPLAY 未设置"
    else:
        try:
            libx11 = ctypes.CDLL("libX11.so.6")
            libxtst = ctypes.CDLL("libXtst.so.6")
            libx11.XOpenDisplay.argtypes = (ctypes.c_char_p,)
            libx11.XOpenDisplay.restype = ctypes.c_void_p
            libx11.XCloseDisplay.argtypes = (ctypes.c_void_p,)
            libx11.XCloseDisplay.restype = ctypes.c_int
            libxtst.XTestQueryExtension.argtypes = (
                ctypes.c_void_p,
                ctypes.POINTER(ctypes.c_int),
                ctypes.POINTER(ctypes.c_int),
                ctypes.POINTER(ctypes.c_int),
                ctypes.POINTER(ctypes.c_int),
            )
            libxtst.XTestQueryExtension.restype = ctypes.c_int

            dpy = libx11.XOpenDisplay(None)
            if not dpy:
                x11_reason = f"无法连接到 DISPLAY={os.environ.get('DISPLAY')}"
            else:
                ev_b, err_b, maj, min_ = ctypes.c_int(), ctypes.c_int(), ctypes.c_int(), ctypes.c_int()
                ok = bool(
                    libxtst.XTestQueryExtension(
                        dpy, ctypes.byref(ev_b), ctypes.byref(err_b), ctypes.byref(maj), ctypes.byref(min_)
                    )
                )
                libx11.XCloseDisplay(dpy)
                if ok:
                    x11_available = True
                    x11_reason = f"可用 (DISPLAY={os.environ.get('DISPLAY')}, XTest {maj.value}.{min_.value})"
                else:
                    x11_reason = "X server 不支持 XTest 扩展"
        except OSError as exc:
            x11_reason = f"缺少 libX11.so.6 / libXtst.so.6 ({exc})"

    return {
        "session": session,
        "is_root": os.geteuid() == 0,
        "uinput_path": uinput_path,
        "uinput_writable": uinput_rw,
        "keyboards": keyboards,
        "denied_events": denied_events,
        "uinput_evdev_ready": bool(uinput_rw and keyboards),
        "x11_available": x11_available,
        "x11_reason": x11_reason,
    }


# ---------------------------------------------------------------------------
# Input Backends (Base / uinput+evdev / X11+XTest / Null)
# ---------------------------------------------------------------------------
class InputBackend:
    name: str = "base"
    description: str = ""

    def send_keys(self, keys: list[str], down: bool) -> int:
        raise NotImplementedError

    def release_all_keys(self) -> None:
        self.send_keys(["F", "J"], down=False)

    def is_key_down(self, key_name: str) -> bool:
        raise NotImplementedError

    def poll_abort_pressed(self) -> bool:
        return self.is_key_down("ESC")

    def prepare_for_playback(self) -> None:
        pass

    def wait_for_q_trigger(self) -> bool:
        raise NotImplementedError

    def close(self) -> None:
        pass


class NullInputBackend(InputBackend):
    """Headless no-op backend for --dry-run and automated verification."""

    name = "null"
    description = "空模拟后端 (Dry-Run / 无键鼠注入)"

    def __init__(self) -> None:
        self.recorded: list[tuple[float, bool, list[str]]] = []

    def send_keys(self, keys: list[str], down: bool) -> int:
        self.recorded.append((time.perf_counter(), down, list(keys)))
        return len(keys)

    def is_key_down(self, key_name: str) -> bool:
        return False

    def wait_for_q_trigger(self) -> bool:
        return True


class UInputEvdevBackend(InputBackend):
    """
    Linux kernel uinput (virtual USB keyboard) + evdev (global physical keyboard reader).
    Works identically on Wayland, X11, XWayland, Wine/Proton, Waydroid, and browsers.
    """

    name = "uinput"
    description = "Linux 内核 uinput + evdev (Wayland / X11 / Wine 全兼容)"

    def __init__(self) -> None:
        self._uinput_fd: int = -1
        self._kbd_fds: dict[int, str] = {}
        self._closed: bool = False
        self._key_buf = bytearray(KEY_BITMAP_BYTES)

        uinput_path = find_uinput_path()
        if not uinput_path:
            raise RuntimeError(
                "未找到 /dev/uinput 设备。请先加载内核模块: sudo modprobe uinput"
            )

        # Open readable physical keyboards BEFORE creating our virtual device
        keyboards, denied = _probe_evdev_keyboards()
        if not keyboards:
            if denied:
                raise PermissionError(
                    f"没有权限读取物理键盘设备 ({len(denied)} 个 /dev/input/event* 被拒绝)。\n"
                    "请使用 sudo ./start.sh 运行，或执行 sudo ./setup_permissions.sh 配置免 sudo 权限。"
                )
            raise RuntimeError(
                "在 /dev/input/event* 中未检测到可用的物理键盘设备。"
            )

        for path, dev_name in keyboards:
            try:
                fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
                self._kbd_fds[fd] = dev_name
            except OSError:
                continue

        if not self._kbd_fds:
            raise RuntimeError("无法打开任何物理键盘设备 (/dev/input/event*)。")

        try:
            self._uinput_fd = os.open(uinput_path, os.O_WRONLY | os.O_NONBLOCK)
            self._setup_virtual_keyboard()
        except Exception:
            self.close()
            raise

    def _setup_virtual_keyboard(self) -> None:
        fd = self._uinput_fd
        fcntl.ioctl(fd, UI_SET_EVBIT, EV_SYN)
        fcntl.ioctl(fd, UI_SET_EVBIT, EV_KEY)

        # Register standard keys 1..57 (KEY_ESC..KEY_SPACE) so systemd-udev tags this
        # virtual device as ID_INPUT_KEYBOARD=1 (required by Mutter/KWin/libinput on Wayland).
        for code in range(1, 58):
            fcntl.ioctl(fd, UI_SET_KEYBIT, code)

        name_bytes = UINPUT_VIRTUAL_NAME.encode("ascii")[: UINPUT_MAX_NAME_SIZE - 1]
        setup_blob = struct.pack(UINPUT_SETUP_FMT, BUS_USB, 0x1234, 0x5678, 1, name_bytes, 0)
        try:
            fcntl.ioctl(fd, UI_DEV_SETUP, setup_blob)
        except OSError as exc:
            if exc.errno not in (errno.EINVAL, errno.ENOTTY):
                raise
            # Legacy kernel (< 4.5) fallback: write struct uinput_user_dev
            legacy_blob = struct.pack(
                UINPUT_USER_DEV_FMT,
                name_bytes,
                BUS_USB,
                0x1234,
                0x5678,
                1,
                0,
                *([0] * 256),
            )
            os.write(fd, legacy_blob)

        fcntl.ioctl(fd, UI_DEV_CREATE)
        # Allow udev + libinput + desktop compositor to attach the new virtual keyboard once
        time.sleep(0.35)

    def send_keys(self, keys: list[str], down: bool) -> int:
        if not keys or self._uinput_fd < 0:
            return 0
        val = 1 if down else 0
        chunks = [
            struct.pack(INPUT_EVENT_FMT, 0, 0, EV_KEY, KEY_NAME_TO_EVDEV[k], val)
            for k in keys
        ]
        chunks.append(struct.pack(INPUT_EVENT_FMT, 0, 0, EV_SYN, SYN_REPORT, 0))
        payload = b"".join(chunks)
        os.write(self._uinput_fd, payload)
        return len(keys)

    def _drop_dead_fds(self, dead: list[int]) -> None:
        for fd in dead:
            self._kbd_fds.pop(fd, None)
            try:
                os.close(fd)
            except OSError:
                pass

    def is_key_down(self, key_name: str) -> bool:
        code = KEY_NAME_TO_EVDEV[key_name]
        dead: list[int] = []
        pressed = False
        for fd in list(self._kbd_fds):
            try:
                # Zero out buffer before ioctl
                buf = self._key_buf
                for i in range(len(buf)):
                    buf[i] = 0
                fcntl.ioctl(fd, EVIOCGKEY(len(buf)), buf)
                if _bit_is_set(buf, code):
                    pressed = True
                    break
            except OSError as exc:
                if exc.errno == errno.ENODEV:
                    dead.append(fd)
        if dead:
            self._drop_dead_fds(dead)
        return pressed

    def _drain_and_check(self, target_codes: tuple[int, ...] = ()) -> Optional[int]:
        """
        Non-blockingly drain all queued evdev input_events from physical keyboards.
        If any EV_KEY press (value == 1) matches target_codes, return that keycode.
        """
        matched: Optional[int] = None
        dead: list[int] = []
        for fd in list(self._kbd_fds):
            while True:
                try:
                    data = os.read(fd, INPUT_EVENT_SIZE * 64)
                except BlockingIOError:
                    break
                except OSError as exc:
                    if exc.errno in (errno.EAGAIN, errno.EWOULDBLOCK):
                        break
                    if exc.errno == errno.ENODEV:
                        dead.append(fd)
                    break
                if not data:
                    break
                if target_codes and matched is None:
                    n = len(data) // INPUT_EVENT_SIZE
                    for i in range(n):
                        _, _, ev_type, code, value = struct.unpack_from(
                            INPUT_EVENT_FMT, data, i * INPUT_EVENT_SIZE
                        )
                        if ev_type == EV_KEY and value == 1 and code in target_codes:
                            matched = code
                            break
        if dead:
            self._drop_dead_fds(dead)
        return matched

    def prepare_for_playback(self) -> None:
        self._drain_and_check()

    def poll_abort_pressed(self) -> bool:
        if self._drain_and_check((KEY_ESC,)) == KEY_ESC:
            return True
        return self.is_key_down("ESC")

    def wait_for_q_trigger(self) -> bool:
        # Ensure Q and ESC are not already held from previous interaction
        while self.is_key_down("Q") or self.is_key_down("ESC"):
            self._drain_and_check()
            time.sleep(0.005)
        self._drain_and_check()

        while self._kbd_fds:
            fds = list(self._kbd_fds)
            try:
                ready, _, _ = select.select(fds, [], [], 0.01)
            except (InterruptedError, OSError):
                continue

            if ready:
                hit = self._drain_and_check((KEY_Q, KEY_ESC))
                if hit == KEY_Q:
                    return True
                if hit == KEY_ESC:
                    return False

            # Safety fallback check via EVIOCGKEY
            if self.is_key_down("Q"):
                return True
            if self.is_key_down("ESC"):
                return False

        return False

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._uinput_fd >= 0:
            try:
                self.release_all_keys()
            except OSError:
                pass
            try:
                fcntl.ioctl(self._uinput_fd, UI_DEV_DESTROY)
            except OSError:
                pass
            try:
                os.close(self._uinput_fd)
            except OSError:
                pass
            self._uinput_fd = -1

        for fd in list(self._kbd_fds):
            try:
                os.close(fd)
            except OSError:
                pass
        self._kbd_fds.clear()


class X11Backend(InputBackend):
    """
    X11 backend using libX11.so.6 (XQueryKeymap) + libXtst.so.6 (XTestFakeKeyEvent).
    Works on X11 sessions without root or udev rules.
    """

    name = "x11"
    description = "X11 + XTest (无需 root，适用于 X11 桌面)"

    def __init__(self) -> None:
        self._dpy = None
        self._closed = False
        self._keymap_buf = (ctypes.c_ubyte * 32)()

        if not os.environ.get("DISPLAY"):
            raise RuntimeError("未检测到 DISPLAY 环境变量，无法使用 X11 后端。")

        self._x11 = ctypes.CDLL("libX11.so.6")
        self._xtst = ctypes.CDLL("libXtst.so.6")

        self._x11.XOpenDisplay.argtypes = (ctypes.c_char_p,)
        self._x11.XOpenDisplay.restype = ctypes.c_void_p
        self._x11.XCloseDisplay.argtypes = (ctypes.c_void_p,)
        self._x11.XCloseDisplay.restype = ctypes.c_int
        self._x11.XKeysymToKeycode.argtypes = (ctypes.c_void_p, ctypes.c_ulong)
        self._x11.XKeysymToKeycode.restype = ctypes.c_ubyte
        self._x11.XQueryKeymap.argtypes = (ctypes.c_void_p, ctypes.c_ubyte * 32)
        self._x11.XQueryKeymap.restype = ctypes.c_int
        self._x11.XFlush.argtypes = (ctypes.c_void_p,)
        self._x11.XFlush.restype = ctypes.c_int

        self._xtst.XTestQueryExtension.argtypes = (
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_int),
            ctypes.POINTER(ctypes.c_int),
            ctypes.POINTER(ctypes.c_int),
            ctypes.POINTER(ctypes.c_int),
        )
        self._xtst.XTestQueryExtension.restype = ctypes.c_int
        self._xtst.XTestFakeKeyEvent.argtypes = (
            ctypes.c_void_p,
            ctypes.c_uint,
            ctypes.c_int,
            ctypes.c_ulong,
        )
        self._xtst.XTestFakeKeyEvent.restype = ctypes.c_int

        dpy = self._x11.XOpenDisplay(None)
        if not dpy:
            raise RuntimeError(f"XOpenDisplay 失败 (DISPLAY={os.environ.get('DISPLAY')})。")
        self._dpy = dpy

        ev_b, err_b, maj, min_ = ctypes.c_int(), ctypes.c_int(), ctypes.c_int(), ctypes.c_int()
        if not self._xtst.XTestQueryExtension(
            self._dpy, ctypes.byref(ev_b), ctypes.byref(err_b), ctypes.byref(maj), ctypes.byref(min_)
        ):
            self.close()
            raise RuntimeError("当前 X Server 不支持 XTest 扩展。")

        self._keycodes: dict[str, int] = {}
        for k, (keysym, fallback_kc) in KEY_NAME_TO_X11.items():
            kc = int(self._x11.XKeysymToKeycode(self._dpy, keysym))
            self._keycodes[k] = kc if kc != 0 else fallback_kc

    def send_keys(self, keys: list[str], down: bool) -> int:
        if not keys or not self._dpy:
            return 0
        is_press = 1 if down else 0
        for k in keys:
            self._xtst.XTestFakeKeyEvent(self._dpy, self._keycodes[k], is_press, 0)
        self._x11.XFlush(self._dpy)
        return len(keys)

    def is_key_down(self, key_name: str) -> bool:
        if not self._dpy:
            return False
        self._x11.XQueryKeymap(self._dpy, self._keymap_buf)
        kc = self._keycodes[key_name]
        return bool(self._keymap_buf[kc >> 3] & (1 << (kc & 7)))

    def wait_for_q_trigger(self) -> bool:
        while self.is_key_down("Q") or self.is_key_down("ESC"):
            time.sleep(0.005)
        while True:
            if self.is_key_down("Q"):
                return True
            if self.is_key_down("ESC"):
                return False
            time.sleep(0.0005)

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._dpy:
            try:
                self.release_all_keys()
            except Exception:
                pass
            try:
                self._x11.XCloseDisplay(self._dpy)
            except Exception:
                pass
            self._dpy = None


def create_input_backend(mode: str = "auto", dry_run: bool = False) -> tuple[InputBackend, list[str]]:
    """
    Create the best available Linux input backend.
    Returns (backend, warnings_list).
    """
    warnings: list[str] = []
    if dry_run:
        return NullInputBackend(), warnings

    mode = mode.lower()
    env = inspect_environment()

    if mode == "uinput":
        return UInputEvdevBackend(), warnings

    if mode == "x11":
        if env["session"] == "wayland":
            warnings.append(
                "当前为 Wayland 会话，X11/XTest 后端仅对 XWayland 窗口有效；"
                "若按 Q 或游戏内无反应，请配置权限后使用 uinput 后端。"
            )
        return X11Backend(), warnings

    # mode == "auto"
    if env["uinput_evdev_ready"]:
        try:
            return UInputEvdevBackend(), warnings
        except Exception as exc:
            warnings.append(f"uinput+evdev 初始化失败，尝试回退 X11: {exc}")

    if env["x11_available"]:
        if env["session"] == "wayland":
            warnings.append(
                "检测到 Wayland 会话，但当前缺少 /dev/uinput 或 /dev/input/event* 权限，已临时回退至 XWayland (X11)。\n"
                "       部分 Wayland 合成器会拦截 XWayland 全局按键监听；若按 Q 没反应，\n"
                "       请使用 `sudo ./start.sh` 或先执行一次 `sudo ./setup_permissions.sh` 启用 uinput 后端。"
            )
        return X11Backend(), warnings

    # Neither uinput+evdev nor X11 is usable — produce actionable Chinese guidance
    reasons = []
    if not env["uinput_path"]:
        reasons.append("- 未找到 /dev/uinput（请先执行: sudo modprobe uinput）")
    elif not env["uinput_writable"]:
        reasons.append(f"- 当前用户无权写入 {env['uinput_path']}")
    if not env["keyboards"]:
        if env["denied_events"]:
            reasons.append(f"- 当前用户无权读取物理键盘设备 (/dev/input/event*, 共 {len(env['denied_events'])} 个被拒绝)")
        else:
            reasons.append("- 未在 /dev/input/event* 中检测到物理键盘设备")
    if not env["x11_available"]:
        reasons.append(f"- X11/XTest 后端不可用 ({env['x11_reason']})")

    msg = (
        "无法初始化任何 Linux 全局键盘输入后端！\n"
        + "\n".join(reasons)
        + "\n\n解决方法:\n"
        "  方法一（推荐，配置一次后永久免 sudo，Wayland/X11 通用）:\n"
        "    sudo ./setup_permissions.sh\n"
        "    （配置后注销重新登录，或运行 newgrp input）\n"
        "  方法二（立即临时运行）:\n"
        "    sudo ./start.sh\n"
        "  方法三（仅 X11 桌面）:\n"
        "    确认已安装 libxtst6 (sudo apt install libxtst6) 且 DISPLAY 环境变量正常。"
    )
    raise RuntimeError(msg)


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
    # In frozen binary mode, load built-in charts first and allow external charts/ next to
    # the executable to override or add new songs without rebuilding.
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
    # so Yellow simultaneous notes fire in a SINGLE atomic kernel/X11 input batch!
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
def _flush_tty_stdin() -> None:
    """Discard any stray Q / ESC bytes buffered by the terminal while waiting or playing."""
    try:
        if sys.stdin.isatty():
            termios.tcflush(sys.stdin.fileno(), termios.TCIFLUSH)
    except Exception:
        pass


def wait_until(target_t: float, backend: Optional[InputBackend] = None) -> bool:
    """
    Hybrid sleep + busy-wait until time.perf_counter() reaches target_t.
    Linux uses hrtimer (clock_nanosleep) so sub-0.1ms precision is achieved naturally.
    Returns False if user pressed ESC to abort, True otherwise.
    """
    while True:
        now = time.perf_counter()
        rem = target_t - now
        if rem <= 0.0:
            return True
        if backend is not None and backend.poll_abort_pressed():
            return False
        if rem > 0.004:
            time.sleep(min(rem - 0.003, 0.015))
        elif rem > 0.0015:
            time.sleep(0.0005)
        # Final 1.5 ms: spin-wait for sub-0.1ms precision


def play_chart(
    chart: dict,
    backend: InputBackend,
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
    print(
        f"曲目时长: {chart['duration']:.2f} 秒 | "
        f"偏移校准: {offset_ms:+.1f} ms | "
        f"紫键连打间隔: {purple_interval_ms:.0f} ms"
    )
    print(f"第一个音符: {' + '.join(first_ev['keys'])} ({first_ev['type']})")
    print(f"输入后端: {backend.description}")
    print("-" * 60)
    print("操作说明:")
    print("  1. 请切回游戏窗口 (XXL WOOFIA) 并开始该曲目。")
    print("  2. 当【第一个音符】到达打击点时，按下 【Q】 键 -> 程序立即按下第一个按键并接管全曲！")
    print("  3. 等待或演奏过程中随时按 【ESC】 键可立即停止。")
    print("=" * 60)
    if dry_run:
        print("[Dry-Run 模式] 自动开始模拟演奏（不发送实际按键）...")
    else:
        print("等待按下 [Q] 键启动... (按 [ESC] 返回选歌)")

    aborted = False
    t0 = time.perf_counter()
    try:
        if not dry_run:
            if not backend.wait_for_q_trigger():
                print("\n[已取消] 返回选歌菜单。")
                return

        t0 = time.perf_counter()
        backend.prepare_for_playback()

        # Immediately fire t=0.0 action(s) without any print overhead first!
        idx = 0
        n_actions = len(schedule)
        while idx < n_actions and schedule[idx][0] <= 0.0001:
            _, is_down, keys, _ = schedule[idx]
            if not dry_run:
                backend.send_keys(keys, down=is_down)
            idx += 1

        print(
            f"[启动!] 已触发第一个按键: {'+'.join(first_ev['keys'])} "
            f"(总按键动作: {n_actions} 次，按 ESC 紧急停止)"
        )

        last_progress_sec = -10
        duration = chart["duration"]

        while idx < n_actions:
            t_rel, is_down, keys, _ = schedule[idx]
            target_t = t0 + t_rel
            if not wait_until(target_t, backend=None if dry_run else backend):
                aborted = True
                break
            if not dry_run:
                backend.send_keys(keys, down=is_down)
            idx += 1

            # Lightweight progress update every 10 seconds (only when next action is > 30ms away)
            sec_int = int(t_rel)
            if sec_int >= last_progress_sec + 10 and (idx >= n_actions or schedule[idx][0] - t_rel > 0.030):
                last_progress_sec = sec_int
                pct = min(100.0, (t_rel / max(duration, 1e-6)) * 100.0)
                print(f"  演奏进度: {t_rel:6.1f}s / {duration:.1f}s ({pct:5.1f}%)")

    except KeyboardInterrupt:
        aborted = True
    finally:
        if not dry_run:
            try:
                backend.release_all_keys()
            except Exception:
                pass
        _flush_tty_stdin()

    if aborted:
        print("\n[已停止] 检测到停止信号/ESC 键，已释放所有按键。")
    else:
        elapsed = time.perf_counter() - t0
        print(f"\n[演奏完成!] {chart['song']} 全部音符已按完 (耗时 {elapsed:.2f}s)。")


def print_diagnostics() -> None:
    env = inspect_environment()
    print("\n" + "-" * 60)
    print("Linux 输入环境诊断:")
    print(f"  桌面会话类型 : {env['session']} (DISPLAY={os.environ.get('DISPLAY') or '未设置'}, WAYLAND_DISPLAY={os.environ.get('WAYLAND_DISPLAY') or '未设置'})")
    print(f"  当前运行身份 : {'root (uid=0)' if env['is_root'] else f'普通用户 (uid={os.geteuid()})'}")
    u_status = "可写" if env["uinput_writable"] else ("存在但无权限" if env["uinput_path"] else "设备不存在")
    print(f"  uinput 设备  : {env['uinput_path'] or '/dev/uinput'} ({u_status})")
    if env["keyboards"]:
        kbd_desc = ", ".join(f"{p} ({n})" for p, n in env["keyboards"][:3])
        if len(env["keyboards"]) > 3:
            kbd_desc += f" 等共 {len(env['keyboards'])} 个"
        print(f"  物理键盘监控 : 可用 - {kbd_desc}")
    else:
        reason = f"{len(env['denied_events'])} 个设备无读取权限" if env["denied_events"] else "未发现物理键盘"
        print(f"  物理键盘监控 : 不可用 ({reason})")
    print(f"  uinput+evdev : {'就绪 (推荐，Wayland/X11 全兼容)' if env['uinput_evdev_ready'] else '未就绪'}")
    print(f"  X11 / XTest  : {env['x11_reason']}")
    print("-" * 60)


def _find_chart(charts: list[dict], choice: str) -> Optional[dict]:
    if choice.isdigit():
        idx = int(choice) - 1
        if 0 <= idx < len(charts):
            return charts[idx]
        return None
    for ch in charts:
        if ch["song"].lower() == choice.lower():
            return ch
    return None


def parse_args(argv: Optional[list[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="XXL WOOFIA 音游自动按键程序 (Linux 版, F / J)"
    )
    parser.add_argument(
        "--backend",
        choices=("auto", "uinput", "x11"),
        default="auto",
        help="选择输入后端: auto (默认自动), uinput (Wayland/X11 内核级), x11 (X11/XTest)",
    )
    parser.add_argument(
        "--song",
        default=None,
        help="直接指定要演奏的曲目编号或歌名 (如 1 或 song1)",
    )
    parser.add_argument(
        "--offset",
        type=float,
        default=0.0,
        help="初始全局偏移毫秒数 (正数延后/负数提前，默认 0.0)",
    )
    parser.add_argument(
        "--purple-interval",
        type=float,
        default=45.0,
        help="紫键连打间隔毫秒数 (25~120，默认 45.0)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="模拟运行，不向系统注入真实按键（可用于测试与验证）",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="仅检测 Linux 输入环境与可用后端并退出",
    )
    return parser.parse_args(argv)


# ---------------------------------------------------------------------------
# Interactive CLI Menu
# ---------------------------------------------------------------------------
def main(argv: Optional[list[str]] = None) -> int:
    args = parse_args(argv)

    if sys.stdout.isatty():
        try:
            sys.stdout.write("\033]0;XXL WOOFIA 音游自动按键程序 (F / J)\007")
            sys.stdout.flush()
        except Exception:
            pass

    print("=" * 60)
    print("     XXL WOOFIA 音游自动按键程序 - Linux 版 (F / J)")
    print("=" * 60)

    if args.check:
        print_diagnostics()
        charts = load_available_charts()
        print(f"已加载谱面数量: {len(charts)} ({', '.join(c['song'] for c in charts) or '无'})")
        return 0

    charts = load_available_charts()
    if not charts:
        print(f"\n[错误] 在 {CHARTS_DIR} 未找到任何谱面 JSON 文件！")
        print("请先运行 python3 tools/build_charts.py 从 MUSICS 文件夹生成谱面。")
        return 1

    try:
        backend, warnings = create_input_backend(mode=args.backend, dry_run=args.dry_run)
    except Exception as exc:
        print(f"\n[错误] {exc}")
        return 1

    atexit.register(backend.close)

    def _handle_signal(signum: int, _frame: object) -> None:
        backend.close()
        raise SystemExit(128 + signum)

    signal.signal(signal.SIGTERM, _handle_signal)

    try:
        print(f"[输入后端] {backend.description}")
        for w in warnings:
            print(f"[提示] {w}")

        offset_ms = float(args.offset)
        purple_interval_ms = min(120.0, max(25.0, float(args.purple_interval)))

        # Direct one-shot song mode if --song was specified
        if args.song is not None:
            selected = _find_chart(charts, args.song.strip())
            if selected is None:
                print(f"[错误] 未找到曲目 '{args.song}'。")
                return 1
            play_chart(
                selected,
                backend=backend,
                offset_ms=offset_ms,
                purple_interval_ms=purple_interval_ms,
                dry_run=args.dry_run,
            )
            return 0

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
            print("  [D] 查看 Linux 输入环境诊断")
            print("  [0] 退出程序")

            try:
                choice = input("\n请问是哪首歌？(输入编号或歌名): ").strip()
            except (EOFError, KeyboardInterrupt):
                print("\n已退出。")
                break

            if not choice or choice == "0" or choice.lower() in ("q", "exit", "quit"):
                print("再见！")
                break

            if choice.lower() == "d":
                print_diagnostics()
                continue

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

            selected = _find_chart(charts, choice)
            if selected is None:
                print(f"[提示] 未找到曲目 '{choice}'，请重新输入编号或歌名。")
                continue

            play_chart(
                selected,
                backend=backend,
                offset_ms=offset_ms,
                purple_interval_ms=purple_interval_ms,
                dry_run=args.dry_run,
            )

        return 0
    finally:
        backend.close()


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except Exception:
        import traceback
        traceback.print_exc()
        if IS_FROZEN:
            try:
                input("\n程序发生异常，按回车键退出...")
            except (EOFError, KeyboardInterrupt):
                pass
        sys.exit(1)
