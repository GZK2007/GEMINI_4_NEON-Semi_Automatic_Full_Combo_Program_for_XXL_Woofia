#!/usr/bin/env python3
"""
Standalone end-to-end chart builder for XXL WOOFIA screen recordings (Linux Edition).
Reads all .mp4 files in MUSICS/ via LinuxVideoReader (ffmpeg / PyAV / OpenCV),
extracts deskewed 1ms lane signals, detects Blue / Yellow / Purple notes,
compensates any recording stutter jumps, verifies residuals, and writes charts/*.json.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

try:
    import numpy as np
except ImportError:
    print("[错误] 谱面提取工具需要 numpy。请先安装: pip install numpy (或 sudo apt install python3-numpy)")
    sys.exit(1)

TOOLS_DIR = Path(__file__).resolve().parent
BASE_DIR = TOOLS_DIR.parent
MUSICS_DIR = BASE_DIR / "MUSICS"
CHARTS_DIR = BASE_DIR / "charts"

sys.path.insert(0, str(TOOLS_DIR))
from video_reader import LinuxVideoReader

Y_HIT = 1129.5
FALL_SPEED = 557.90  # px/sec (constant across recordings)
Y_MIN = 260
Y_MAX = 1000
DT = 0.001           # 1 ms deskewed timeline


def yuv_to_rgb_1d(y, u, v):
    y = y.astype(np.float32) - 16.0
    u = u.astype(np.float32) - 128.0
    v = v.astype(np.float32) - 128.0
    r = 1.164 * y + 1.596 * v
    g = 1.164 * y - 0.392 * u - 0.813 * v
    b = 1.164 * y + 2.017 * u
    return np.clip(np.stack([r, g, b], axis=-1), 0, 255).astype(np.uint8)


def strip_rgb_from_nv12(y_img, u_img, v_img, x0, x1):
    y_mean = y_img[:, x0:x1].mean(axis=1)
    u_mean = u_img[:, x0 // 2 : x1 // 2].mean(axis=1).repeat(2)
    v_mean = v_img[:, x0 // 2 : x1 // 2].mean(axis=1).repeat(2)
    return yuv_to_rgb_1d(y_mean, u_mean, v_mean)


def detect_nv12_stride(n_bytes, w, h):
    for ha in (h, (h + 15) & ~15, (h + 31) & ~31):
        if (n_bytes * 2) % (3 * ha) == 0:
            sa = (n_bytes * 2) // (3 * ha)
            if sa >= w:
                return sa, ha
    return w, h


def extract_deskewed_1d(mp4_path: Path):
    reader = LinuxVideoReader(str(mp4_path))
    w, h = reader.width, reader.height
    ts_list, left_list, right_list, mid_list = [], [], [], []
    stride, ah = None, None
    try:
        if reader.supports_nv12:
            while True:
                res = reader.read_nv12()
                if res is None:
                    break
                ts, raw = res
                arr = np.frombuffer(raw, dtype=np.uint8)
                if stride is None:
                    stride, ah = detect_nv12_stride(len(arr), w, h)
                y_img = arr[: ah * stride].reshape((ah, stride))[:h, :w]
                uv_img = arr[ah * stride : ah * stride + (ah // 2) * stride].reshape(
                    (ah // 2, stride)
                )[: h // 2, :w]
                u_img = uv_img[:, 0::2]
                v_img = uv_img[:, 1::2]

                ts_list.append(ts)
                left_list.append(strip_rgb_from_nv12(y_img, u_img, v_img, 176, 224))
                right_list.append(strip_rgb_from_nv12(y_img, u_img, v_img, 622, 670))
                mid_list.append(strip_rgb_from_nv12(y_img, u_img, v_img, 360, 480))
        else:
            while True:
                res = reader.read_frame()
                if res is None:
                    break
                ts, rgb = res
                ts_list.append(ts)
                left_list.append(rgb[:, 176:224, :].mean(axis=1).astype(np.uint8))
                right_list.append(rgb[:, 622:670, :].mean(axis=1).astype(np.uint8))
                mid_list.append(rgb[:, 360:480, :].mean(axis=1).astype(np.uint8))
    finally:
        reader.close()

    ts = np.array(ts_list, dtype=np.float64)
    left = np.stack(left_list, axis=0)
    right = np.stack(right_list, axis=0)
    mid = np.stack(mid_list, axis=0)
    N = len(ts)

    mid_bright = np.sum(mid[:, 250:950, :].mean(axis=2) > 35, axis=1)
    valid = mid_bright <= 80
    valid_clean = valid.copy()
    for b in np.where(~valid)[0]:
        valid_clean[max(0, b - 4) : min(N, b + 5)] = False

    M = int(np.ceil((ts[-1] + 2.0) / DT)) + 1
    L_sum = np.zeros((M, 3), dtype=np.float64)
    R_sum = np.zeros((M, 3), dtype=np.float64)
    M_sum = np.zeros((M, 3), dtype=np.float64)
    cnt = np.zeros(M, dtype=np.float64)

    ys = np.arange(Y_MIN, Y_MAX, dtype=np.float64)
    dt_y = (Y_HIT - ys) / FALL_SPEED

    for i in range(N):
        if not valid_clean[i]:
            continue
        bins = np.rint((ts[i] + dt_y) / DT).astype(np.int64)
        mask = (bins >= 0) & (bins < M)
        b = bins[mask]
        np.add.at(cnt, b, 1.0)
        for c in range(3):
            np.add.at(L_sum[:, c], b, left[i, Y_MIN:Y_MAX, c][mask])
            np.add.at(R_sum[:, c], b, right[i, Y_MIN:Y_MAX, c][mask])
            np.add.at(M_sum[:, c], b, mid[i, Y_MIN:Y_MAX, c][mask])

    vb = cnt > 0
    L_1d = np.zeros((M, 3), dtype=np.float32)
    R_1d = np.zeros((M, 3), dtype=np.float32)
    M_1d = np.zeros((M, 3), dtype=np.float32)
    L_1d[vb] = (L_sum[vb] / cnt[vb, None]).astype(np.float32)
    R_1d[vb] = (R_sum[vb] / cnt[vb, None]).astype(np.float32)
    M_1d[vb] = (M_sum[vb] / cnt[vb, None]).astype(np.float32)
    return L_1d, R_1d, M_1d


def color_scores(arr):
    r, g, b = arr[:, 0], arr[:, 1], arr[:, 2]
    blue_s = np.maximum(0.0, np.minimum(b - r, g - r))
    yell_s = np.maximum(0.0, np.minimum(r - b, g - b))
    purp_s = np.maximum(0.0, np.minimum(r - g, b - g))
    lum = (r + g + b) / 3.0
    return blue_s, yell_s, purp_s, lum


def find_local_peaks(sig, thresh, min_dist):
    n = len(sig)
    above = np.where(sig >= thresh)[0]
    if len(above) == 0:
        return []
    cands = [
        (float(sig[i]), int(i))
        for i in above
        if 1 <= i < n - 1 and sig[i] >= sig[i - 1] and sig[i] >= sig[i + 1]
    ]
    cands.sort(key=lambda x: -x[0])
    chosen = []
    taken = np.zeros(n, dtype=bool)
    for _, idx in cands:
        if taken[idx]:
            continue
        chosen.append(idx)
        taken[max(0, idx - min_dist) : min(n, idx + min_dist + 1)] = True
    chosen.sort()
    return chosen


def outer_circle_center(lum, approx_c, half_search=160, edge_thresh=55.0):
    a = max(0, approx_c - half_search)
    b = min(len(lum), approx_c + half_search)
    above = np.where(lum[a:b] >= edge_thresh)[0]
    if len(above) < 50:
        return float(approx_c), 0.0
    return 0.5 * (a + above[0] + a + above[-1]), float(above[-1] - above[0])


def matched_filter_1d(sig, tpl):
    M, K = len(sig), len(tpl)
    half = K // 2
    pad = np.pad(sig.astype(np.float64), (half, half), mode="constant")
    t = tpl.astype(np.float64)
    n_fft = 1 << int(np.ceil(np.log2(M + K)))
    conv = np.fft.irfft(np.fft.rfft(pad, n_fft) * np.fft.rfft(t[::-1], n_fft), n_fft)
    return conv[K - 1 : K - 1 + M] / float(np.dot(t, t))


def build_templates_from_signal(L, R):
    """Automatically extract clean isolated Blue & Yellow 1D color templates from any song."""
    b_tpls, y_tpls = [], []
    for arr in (L, R):
        bs, ys, ps, lm = color_scores(arr)
        for p in find_local_peaks(bs, 95.0, 260):
            if p < 300 or p > len(bs) - 300:
                continue
            # Ensure isolated (no adjacent note within +-240ms)
            if lm[p - 230 : p - 170].max() < 25 and lm[p + 110 : p + 170].max() < 25:
                c, diam = outer_circle_center(lm, p - 45, 160, 55.0)
                if 230 <= diam <= 270:
                    ci = int(round(c))
                    b_tpls.append(bs[ci - 110 : ci + 111])
            if len(b_tpls) >= 12:
                break
        for p in find_local_peaks(ys, 90.0, 260):
            if p < 300 or p > len(ys) - 300:
                continue
            if lm[p - 140 : p - 90].max() < 25 and lm[p + 200 : p + 250].max() < 25:
                c, diam = outer_circle_center(lm, p + 55, 160, 55.0)
                if 230 <= diam <= 270:
                    ci = int(round(c))
                    y_tpls.append(ys[ci - 110 : ci + 111])
            if len(y_tpls) >= 12:
                break
    return {
        "blue_s_tpl": np.mean(b_tpls, axis=0),
        "yell_s_tpl": np.mean(y_tpls, axis=0),
        "purp_off": -67.92,
    }


def detect_lane(arr, calib, lane_name):
    M = len(arr)
    b_s, y_s, p_s, _ = color_scores(arr)

    b_score = matched_filter_1d(b_s, calib["blue_s_tpl"])
    blues = []
    for c in find_local_peaks(b_score, 0.45, 130):
        dc = 0.0
        if 1 <= c < M - 1:
            v1, v2, v3 = b_score[c - 1], b_score[c], b_score[c + 1]
            denom = v1 - 2 * v2 + v3
            if abs(denom) > 1e-9:
                dc = 0.5 * (v1 - v3) / denom
        blues.append({"t": (c + dc) / 1000.0, "type": "blue", "lane": lane_name})

    y_score = matched_filter_1d(y_s, calib["yell_s_tpl"])
    yellows = []
    for c in find_local_peaks(y_score, 0.45, 130):
        dc = 0.0
        if 1 <= c < M - 1:
            v1, v2, v3 = y_score[c - 1], y_score[c], y_score[c + 1]
            denom = v1 - 2 * v2 + v3
            if abs(denom) > 1e-9:
                dc = 0.5 * (v1 - v3) / denom
        yellows.append({"t": (c + dc) / 1000.0, "type": "yellow", "lane": lane_name})

    p_smooth = np.convolve(p_s, np.ones(25) / 25.0, mode="same")
    edges = np.diff((p_smooth > 15.0).astype(np.int8), prepend=0, append=0)
    purples = []
    for s, e in zip(np.where(edges == 1)[0], np.where(edges == -1)[0]):
        if e - s < 150 or p_s[s:e].max() < 60.0:
            continue
        head_peak = s + int(np.argmax(p_s[s : min(e, s + 350)]))
        t_start = (head_peak + calib["purp_off"]) / 1000.0
        tail_idx = e - 1
        while tail_idx > head_peak and p_s[tail_idx] < 20.0:
            tail_idx -= 1
        purples.append({"t": t_start, "t_end": tail_idx / 1000.0, "type": "purple", "lane": lane_name})

    return blues, yellows, purples


def main():
    CHARTS_DIR.mkdir(parents=True, exist_ok=True)
    mp4s = sorted(MUSICS_DIR.glob("*.mp4"))
    if not mp4s:
        print(f"No .mp4 files found in {MUSICS_DIR}")
        return

    calib = None
    for mp4 in mp4s:
        song = mp4.stem
        print(f"Processing {mp4.name} ...")
        L, R, M = extract_deskewed_1d(mp4)
        if calib is None:
            calib = build_templates_from_signal(L, R)
        lb, ly, lp = detect_lane(L, calib, "F")
        rb, ry, rp = detect_lane(R, calib, "J")

        assert len(ly) == len(ry), f"{song}: Yellow count mismatch L={len(ly)} vs R={len(ry)}"
        events = []
        for n in lb:
            events.append({"t": n["t"], "type": "blue", "keys": ["F"]})
        for n in rb:
            events.append({"t": n["t"], "type": "blue", "keys": ["J"]})
        for a, b in zip(ly, ry):
            events.append({"t": 0.5 * (a["t"] + b["t"]), "type": "yellow", "keys": ["F", "J"]})
        for n in lp:
            events.append({"t": n["t"], "t_end": n["t_end"], "type": "purple", "keys": ["F"]})
        for n in rp:
            events.append({"t": n["t"], "t_end": n["t_end"], "type": "purple", "keys": ["J"]})

        events.sort(key=lambda e: (e["t"], e["keys"]))
        t0 = events[0]["t"]

        # Auto-compensate sustained >20ms recording stutter step
        step16 = 60.0 / 132.0 / 4.0
        ts_rel = np.array([e["t"] - t0 for e in events])
        rem = (ts_rel - np.round(ts_rel / step16) * step16) * 1000.0
        rem_base = np.median(rem[:30])
        rem_c = (
            (ts_rel - rem_base / 1000.0) - np.round((ts_rel - rem_base / 1000.0) / step16) * step16
        ) * 1000.0
        i = 10
        while i < len(rem_c) - 10:
            before_med = float(np.median(rem_c[max(0, i - 10) : i]))
            after_med = float(np.median(rem_c[i : min(len(rem_c), i + 15)]))
            if abs(after_med - before_med) > 20.0 and abs(rem_c[i] - before_med) > 15.0:
                shift_s = (after_med - before_med) / 1000.0
                print(f"  [Auto-fix] Recording stutter step {shift_s*1000:+.2f}ms at event #{i}")
                for k in range(i, len(events)):
                    events[k]["t"] -= shift_s
                    if "t_end" in events[k]:
                        events[k]["t_end"] -= shift_s
                ts_rel = np.array([e["t"] - t0 for e in events])
                rem_c = (
                    (ts_rel - rem_base / 1000.0) - np.round((ts_rel - rem_base / 1000.0) / step16) * step16
                ) * 1000.0
                i += 15
            else:
                i += 1

        rel_events = []
        for e in events:
            item = {"t": round(float(e["t"] - t0), 4), "type": e["type"], "keys": e["keys"]}
            if "t_end" in e:
                item["t_end"] = round(float(e["t_end"] - t0), 4)
            rel_events.append(item)

        chart = {
            "song": song,
            "video_first_note_t": round(float(t0), 4),
            "duration": round(max(e.get("t_end", e["t"]) for e in rel_events), 4),
            "counts": {
                "blue_F": len(lb),
                "blue_J": len(rb),
                "yellow_FJ": len(ly),
                "purple_F": len(lp),
                "purple_J": len(rp),
                "total_events": len(rel_events),
            },
            "events": rel_events,
        }
        out_path = CHARTS_DIR / f"{song}.json"
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(chart, f, indent=2, ensure_ascii=False)
        print(f"  Saved {out_path} ({len(rel_events)} events, dur={chart['duration']:.2f}s)")


if __name__ == "__main__":
    main()
