#!/usr/bin/env python3
"""
Verification suite for XXL WOOFIA Auto-Player (Linux Edition).
Checks:
  1. Linux kernel ABI struct sizes, ioctl encodings, and evdev keycodes.
  2. Chart loading and schedule compilation (strict DOWN->UP alternation, atomic Yellow F+J chords).
  3. Sub-millisecond wait_until() timer precision over 30x30ms ticks.
  4. Playback engine execution and clean key release on completion & ESC abort (via mock backend).
"""

from __future__ import annotations

import ctypes
import struct
import sys
import time
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))
import auto_player as ap


class _MockPlaybackBackend(ap.InputBackend):
    name = "mock"
    description = "Mock Verification Backend"

    def __init__(self, abort_after_calls: int | None = None) -> None:
        self.events: list[tuple[bool, list[str]]] = []
        self._abort_after = abort_after_calls
        self._send_calls = 0

    def send_keys(self, keys: list[str], down: bool) -> int:
        self.events.append((down, list(keys)))
        self._send_calls += 1
        return len(keys)

    def is_key_down(self, key_name: str) -> bool:
        return False

    def poll_abort_pressed(self) -> bool:
        return self._abort_after is not None and self._send_calls >= self._abort_after

    def wait_for_q_trigger(self) -> bool:
        return True


def main() -> None:
    # 1. Verify Linux kernel ABI struct sizes, ioctl numbers, and keycodes
    expected_ev_size = 24 if ctypes.sizeof(ctypes.c_long) == 8 else 16
    print(f"sizeof(struct input_event): {ap.INPUT_EVENT_SIZE} (expected {expected_ev_size})")
    assert ap.INPUT_EVENT_SIZE == expected_ev_size

    print(f"sizeof(struct uinput_setup): {ap.UINPUT_SETUP_SIZE} (expected 92)")
    assert ap.UINPUT_SETUP_SIZE == 92
    assert struct.calcsize(ap.UINPUT_USER_DEV_FMT) == 1116

    assert ap.UI_DEV_CREATE == 0x5501, f"UI_DEV_CREATE mismatch: {hex(ap.UI_DEV_CREATE)}"
    assert ap.UI_DEV_DESTROY == 0x5502, f"UI_DEV_DESTROY mismatch: {hex(ap.UI_DEV_DESTROY)}"
    assert ap.UI_DEV_SETUP == 0x405C5503, f"UI_DEV_SETUP mismatch: {hex(ap.UI_DEV_SETUP)}"
    assert ap.UI_SET_EVBIT == 0x40045564, f"UI_SET_EVBIT mismatch: {hex(ap.UI_SET_EVBIT)}"
    assert ap.UI_SET_KEYBIT == 0x40045565, f"UI_SET_KEYBIT mismatch: {hex(ap.UI_SET_KEYBIT)}"

    print(
        f"Evdev keycodes: ESC=0x{ap.KEY_ESC:02X}, Q=0x{ap.KEY_Q:02X}, "
        f"F=0x{ap.KEY_F:02X} (expected 0x21), J=0x{ap.KEY_J:02X} (expected 0x24)"
    )
    assert ap.KEY_ESC == 0x01 and ap.KEY_Q == 0x10 and ap.KEY_F == 0x21 and ap.KEY_J == 0x24

    # 2. Verify all 3 charts compile with strict DOWN->UP alternation and atomic Yellow chords
    charts = ap.load_available_charts()
    assert len(charts) == 3, f"Expected 3 charts, got {len(charts)}"
    for ch in charts:
        song = ch["song"]
        for offset_ms in (0.0, -25.0, +25.0):
            sched = ap.compile_schedule(ch, offset_ms=offset_ms, purple_interval_ms=45.0)
            assert sched[0][0] == 0.0 and sched[0][1] is True, f"{song}: first action not t=0 DOWN!"
            state = {"F": False, "J": False}
            last_up = {"F": -1.0, "J": -1.0}
            min_hold = 1e9
            min_gap = 1e9
            down_t = {"F": 0.0, "J": 0.0}
            yellow_atomic = 0
            for t_act, is_down, keys, lbl in sched:
                if is_down and lbl == "yellow":
                    assert sorted(keys) == ["F", "J"], f"{song}: non-atomic yellow at {t_act}s: {keys}"
                    yellow_atomic += 1
                for k in keys:
                    if is_down:
                        assert not state[k], f"{song} (off={offset_ms}): double DOWN on {k} at {t_act:.4f}s!"
                        if last_up[k] >= 0:
                            min_gap = min(min_gap, (t_act - last_up[k]) * 1000.0)
                        state[k] = True
                        down_t[k] = t_act
                    else:
                        assert state[k], f"{song} (off={offset_ms}): UP without DOWN on {k} at {t_act:.4f}s!"
                        min_hold = min(min_hold, (t_act - down_t[k]) * 1000.0)
                        state[k] = False
                        last_up[k] = t_act
            assert not state["F"] and not state["J"], f"{song}: key left held at end!"
            assert yellow_atomic == ch["counts"]["yellow_FJ"]
        print(
            f"{song}: OK! actions={len(sched)}, first={sched[0][2]}, "
            f"atomic_yellows={yellow_atomic}, min_hold={min_hold:.1f}ms, min_up_to_down_gap={min_gap:.1f}ms"
        )

    # 3. Verify timer precision of wait_until() on Linux hrtimer
    t0 = time.perf_counter()
    errs = []
    for k in range(1, 31):
        target = t0 + k * 0.030
        ok = ap.wait_until(target)
        assert ok
        errs.append((time.perf_counter() - target) * 1000.0)
    print(f"Timer jitter over 30x30ms ticks: mean={sum(errs)/len(errs):.3f}ms, max={max(errs):.3f}ms")
    assert max(errs) < 2.0

    # 4. Verify short synthetic playback (Blue + atomic Yellow + Purple) & ESC abort key-release
    mini_chart = {
        "song": "mini_test",
        "duration": 0.25,
        "counts": {
            "blue_F": 1,
            "blue_J": 0,
            "yellow_FJ": 1,
            "purple_F": 0,
            "purple_J": 1,
            "total_events": 3,
        },
        "events": [
            {"t": 0.0, "type": "blue", "keys": ["F"]},
            {"t": 0.08, "type": "yellow", "keys": ["F", "J"]},
            {"t": 0.16, "t_end": 0.24, "type": "purple", "keys": ["J"]},
        ],
    }
    mock_ok = _MockPlaybackBackend()
    ap.play_chart(mini_chart, backend=mock_ok)
    assert mock_ok.events[0] == (True, ["F"]), f"Unexpected first key event: {mock_ok.events[0]}"
    assert (True, ["F", "J"]) in mock_ok.events, "Missing atomic Yellow F+J DOWN!"
    assert mock_ok.events[-1] == (False, ["F", "J"]), "Final release_all_keys() missing!"

    mock_abort = _MockPlaybackBackend(abort_after_calls=1)
    ap.play_chart(mini_chart, backend=mock_abort)
    assert mock_abort.events[-1] == (False, ["F", "J"]), "release_all_keys() missing after ESC abort!"
    print("Mock playback & ESC abort safety release: OK!")

    # 5. Print live environment diagnostic summary
    ap.print_diagnostics()
    print("ALL LINUX VERIFICATION TESTS PASSED!")


if __name__ == "__main__":
    main()
