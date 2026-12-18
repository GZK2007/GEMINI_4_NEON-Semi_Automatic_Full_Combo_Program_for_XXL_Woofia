import ctypes
import sys
import time

sys.path.insert(0, r"E:\XXL_AUTO_AP_DEVELOP")
import auto_player as ap


def main():
    # 1. Verify Win32 INPUT struct size & scan codes
    size_in = ctypes.sizeof(ap.INPUT)
    print(f"sizeof(INPUT): {size_in} (expected 40 on x64)")
    assert size_in == 40
    scan_f = ap.user32.MapVirtualKeyW(ap.VK_F, ap.MAPVK_VK_TO_VSC)
    scan_j = ap.user32.MapVirtualKeyW(ap.VK_J, ap.MAPVK_VK_TO_VSC)
    print(f"Scan codes: F=0x{scan_f:02X} (expected 0x21), J=0x{scan_j:02X} (expected 0x24)")
    assert scan_f == 0x21 and scan_j == 0x24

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

    # 3. Verify timer precision of wait_until() with timeBeginPeriod(1)
    ap.winmm.timeBeginPeriod(1)
    try:
        t0 = time.perf_counter()
        errs = []
        for k in range(1, 31):
            target = t0 + k * 0.030
            ok = ap.wait_until(target)
            assert ok
            errs.append((time.perf_counter() - target) * 1000.0)
    finally:
        ap.winmm.timeEndPeriod(1)
    print(f"Timer jitter over 30x30ms ticks: mean={sum(errs)/len(errs):.3f}ms, max={max(errs):.3f}ms")
    assert max(errs) < 2.0
    print("ALL VERIFICATION TESTS PASSED!")


if __name__ == "__main__":
    main()
