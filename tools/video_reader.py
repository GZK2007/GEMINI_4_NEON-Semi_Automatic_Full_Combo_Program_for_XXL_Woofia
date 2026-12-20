#!/usr/bin/env python3
"""
Linux video reader for XXL WOOFIA chart extraction (replaces Windows mf_reader.py).
Provides the same interface as MFVideoReader:
  - reader.width, reader.height, reader.fps, reader.stride
  - reader.read_nv12() -> (timestamp_sec, raw_nv12_bytes) | None
  - reader.read_frame() -> (timestamp_sec, rgb_uint8_hwc) | None
  - reader.close()

Automatically selects the first available Linux backend:
  1. ffmpeg + ffprobe (recommended: zero extra Python video packages, exact VFR PTS)
  2. PyAV (`av`) (native libavcodec bindings, exact VFR PTS)
  3. OpenCV (`cv2`) (fallback, RGB frame output)
"""

from __future__ import annotations

import json
import queue
import re
import shutil
import subprocess
import threading
from pathlib import Path
from typing import Optional

import numpy as np


def nv12_to_rgb(raw_bytes: bytes, width: int, height: int, stride: Optional[int] = None) -> np.ndarray:
    """Fast vectorized NV12 -> RGB uint8 conversion with automatic macroblock padding detection."""
    arr = np.frombuffer(raw_bytes, dtype=np.uint8)
    n = len(arr)
    aligned_h = height
    if stride is None or stride * height * 3 // 2 != n:
        found = False
        for ha in (height, (height + 15) & ~15, (height + 31) & ~31):
            if (n * 2) % (3 * ha) == 0:
                sa = (n * 2) // (3 * ha)
                if sa >= width:
                    stride, aligned_h = sa, ha
                    found = True
                    break
        if not found:
            stride = width
            aligned_h = height
    y_plane = arr[: aligned_h * stride].reshape((aligned_h, stride))[:height, :width].astype(np.float32)
    uv_offset = aligned_h * stride
    uv_plane = arr[uv_offset : uv_offset + (aligned_h // 2) * stride].reshape(
        (aligned_h // 2, stride)
    )[: height // 2, :width]
    u = uv_plane[:, 0::2].repeat(2, axis=0).repeat(2, axis=1).astype(np.float32) - 128.0
    v = uv_plane[:, 1::2].repeat(2, axis=0).repeat(2, axis=1).astype(np.float32) - 128.0
    y = y_plane - 16.0
    r = 1.164 * y + 1.596 * v
    g = 1.164 * y - 0.392 * u - 0.813 * v
    b = 1.164 * y + 2.017 * u
    rgb = np.stack([r, g, b], axis=-1)
    return np.clip(rgb, 0, 255).astype(np.uint8)


_SHOWINFO_PTS_RE = re.compile(r"\bn:\s*(\d+)\b.*?\bpts_time:([+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)")


def _parse_frac(s: str, default: float = 30.0) -> float:
    if not s or s == "0/0":
        return default
    if "/" in s:
        num, den = s.split("/", 1)
        d = float(den)
        return float(num) / d if d > 0 else default
    return float(s)


def _ffmpeg_supports_fps_mode(ffmpeg_bin: str) -> bool:
    try:
        res = subprocess.run(
            [ffmpeg_bin, "-hide_banner", "-h"],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=5,
            check=False,
        )
        return "fps_mode" in res.stdout
    except Exception:
        return False


class _FFmpegVideoBackend:
    """Single-pass ffmpeg NV12 decoder with exact VFR PTS parsed from showinfo."""

    def __init__(self, path: str, ffmpeg_bin: str, ffprobe_bin: str) -> None:
        probe_cmd = [
            ffprobe_bin,
            "-v", "error",
            "-select_streams", "v:0",
            "-show_entries", "stream=width,height,r_frame_rate,avg_frame_rate",
            "-of", "json",
            path,
        ]
        probe = subprocess.run(
            probe_cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=True,
        )
        info = json.loads(probe.stdout)
        streams = info.get("streams", [])
        if not streams:
            raise RuntimeError(f"ffprobe 未找到视频轨: {path}")
        st = streams[0]
        self.width = int(st["width"])
        self.height = int(st["height"])
        self.stride = self.width
        self.fps = _parse_frac(st.get("avg_frame_rate") or st.get("r_frame_rate", ""), 30.0)
        self._frame_bytes = self.width * self.height * 3 // 2
        self._frame_idx = 0
        self._pts_queue: queue.Queue[Optional[float]] = queue.Queue()

        sync_args = (
            ["-fps_mode", "passthrough"]
            if _ffmpeg_supports_fps_mode(ffmpeg_bin)
            else ["-vsync", "0"]
        )
        cmd = [
            ffmpeg_bin,
            "-hide_banner",
            "-nostats",
            "-loglevel", "info",
            "-i", path,
            *sync_args,
            "-vf", "showinfo",
            "-f", "rawvideo",
            "-pix_fmt", "nv12",
            "pipe:1",
        ]
        self._proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            bufsize=self._frame_bytes * 2,
        )
        self._stderr_thread = threading.Thread(target=self._read_stderr, daemon=True)
        self._stderr_thread.start()

    def _read_stderr(self) -> None:
        assert self._proc.stderr is not None
        try:
            for raw_line in self._proc.stderr:
                line = raw_line.decode("utf-8", errors="replace")
                m = _SHOWINFO_PTS_RE.search(line)
                if m:
                    self._pts_queue.put(float(m.group(2)))
        finally:
            self._pts_queue.put(None)

    def _read_exact(self, n: int) -> Optional[bytes]:
        assert self._proc.stdout is not None
        buf = bytearray()
        while len(buf) < n:
            chunk = self._proc.stdout.read(n - len(buf))
            if not chunk:
                return None
            buf.extend(chunk)
        return bytes(buf)

    def read_nv12(self) -> Optional[tuple[float, bytes]]:
        raw = self._read_exact(self._frame_bytes)
        if raw is None:
            return None
        ts: Optional[float] = None
        try:
            ts = self._pts_queue.get(timeout=5.0)
        except queue.Empty:
            ts = None
        if ts is None:
            ts = self._frame_idx / max(self.fps, 1e-6)
        self._frame_idx += 1
        return ts, raw

    def read_frame(self) -> Optional[tuple[float, np.ndarray]]:
        res = self.read_nv12()
        if res is None:
            return None
        ts, raw = res
        return ts, nv12_to_rgb(raw, self.width, self.height, self.stride)

    def close(self) -> None:
        proc = getattr(self, "_proc", None)
        if proc is not None:
            self._proc = None
            try:
                if proc.stdout:
                    proc.stdout.close()
            except Exception:
                pass
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=3)
            try:
                if proc.stderr:
                    proc.stderr.close()
            except Exception:
                pass


class _PyAVVideoBackend:
    """PyAV (`av`) backend with native NV12 planes and exact PTS."""

    def __init__(self, path: str) -> None:
        import av

        self._container = av.open(path)
        self._stream = self._container.streams.video[0]
        self._stream.thread_type = "AUTO"
        self.width = int(self._stream.width)
        self.height = int(self._stream.height)
        self.stride = self.width
        self.fps = float(self._stream.average_rate or 30.0)
        self._iter = self._container.decode(video=0)
        self._frame_idx = 0

    def _frame_ts(self, frame: object) -> float:
        pts = getattr(frame, "pts", None)
        tb = getattr(frame, "time_base", None) or self._stream.time_base
        if pts is not None and tb is not None:
            return float(pts * tb)
        return self._frame_idx / max(self.fps, 1e-6)

    def read_nv12(self) -> Optional[tuple[float, bytes]]:
        try:
            frame = next(self._iter)
        except StopIteration:
            return None
        ts = self._frame_ts(frame)
        self._frame_idx += 1
        nv12 = frame.reformat(format="nv12")
        # Repack planes tightly to width * height * 3 // 2
        y = np.asarray(nv12.planes[0]).reshape((self.height, nv12.planes[0].line_size))[:, : self.width]
        uv = np.asarray(nv12.planes[1]).reshape((self.height // 2, nv12.planes[1].line_size))[:, : self.width]
        return ts, (np.ascontiguousarray(y).tobytes() + np.ascontiguousarray(uv).tobytes())

    def read_frame(self) -> Optional[tuple[float, np.ndarray]]:
        try:
            frame = next(self._iter)
        except StopIteration:
            return None
        ts = self._frame_ts(frame)
        self._frame_idx += 1
        return ts, frame.to_ndarray(format="rgb24")

    def close(self) -> None:
        if getattr(self, "_container", None) is not None:
            self._container.close()
            self._container = None


class _OpenCVVideoBackend:
    """OpenCV (`cv2`) fallback backend (outputs RGB frames)."""

    def __init__(self, path: str) -> None:
        import cv2

        self._cv2 = cv2
        self._cap = cv2.VideoCapture(path)
        if not self._cap.isOpened():
            raise RuntimeError(f"OpenCV 无法打开视频: {path}")
        self.width = int(self._cap.get(cv2.CAP_PROP_FRAME_WIDTH))
        self.height = int(self._cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        self.stride = self.width
        fps = float(self._cap.get(cv2.CAP_PROP_FPS))
        self.fps = fps if fps > 0 else 30.0
        self._frame_idx = 0

    def read_nv12(self) -> Optional[tuple[float, bytes]]:
        raise NotImplementedError("OpenCV 后端仅支持 RGB 输出，请使用 read_frame()。")

    def read_frame(self) -> Optional[tuple[float, np.ndarray]]:
        ok, bgr = self._cap.read()
        if not ok:
            return None
        pos_ms = float(self._cap.get(self._cv2.CAP_PROP_POS_MSEC))
        ts = pos_ms / 1000.0 if pos_ms > 0 or self._frame_idx == 0 else (self._frame_idx / self.fps)
        self._frame_idx += 1
        rgb = bgr[:, :, ::-1].copy()
        return ts, rgb

    def close(self) -> None:
        if getattr(self, "_cap", None) is not None:
            self._cap.release()
            self._cap = None


class LinuxVideoReader:
    """Unified Linux video reader facade."""

    def __init__(self, path: str, backend: str = "auto") -> None:
        self.path = str(path)
        self.backend_name = ""
        self._impl: object

        if backend in ("auto", "ffmpeg"):
            ffmpeg_bin = shutil.which("ffmpeg")
            ffprobe_bin = shutil.which("ffprobe")
            if ffmpeg_bin and ffprobe_bin:
                self._impl = _FFmpegVideoBackend(self.path, ffmpeg_bin, ffprobe_bin)
                self.backend_name = "ffmpeg"
                self._sync_meta()
                return
            if backend == "ffmpeg":
                raise RuntimeError("未找到 ffmpeg / ffprobe，请先安装: sudo apt install ffmpeg")

        if backend in ("auto", "pyav"):
            try:
                self._impl = _PyAVVideoBackend(self.path)
                self.backend_name = "pyav"
                self._sync_meta()
                return
            except ImportError:
                if backend == "pyav":
                    raise RuntimeError("未安装 PyAV，请执行: pip install av")

        if backend in ("auto", "opencv"):
            try:
                self._impl = _OpenCVVideoBackend(self.path)
                self.backend_name = "opencv"
                self._sync_meta()
                return
            except ImportError:
                if backend == "opencv":
                    raise RuntimeError("未安装 OpenCV，请执行: pip install opencv-python")

        raise RuntimeError(
            "未检测到可用的 Linux 视频解码后端！\n"
            "请任选其一安装后再运行谱面提取工具:\n"
            "  1) 推荐: sudo apt install ffmpeg   (或 dnf/pacman 安装 ffmpeg)\n"
            "  2) 或者: pip install av\n"
            "  3) 或者: pip install opencv-python"
        )

    def _sync_meta(self) -> None:
        self.width: int = self._impl.width
        self.height: int = self._impl.height
        self.fps: float = self._impl.fps
        self.stride: int = self._impl.stride

    @property
    def supports_nv12(self) -> bool:
        return self.backend_name in ("ffmpeg", "pyav")

    def read_nv12(self) -> Optional[tuple[float, bytes]]:
        return self._impl.read_nv12()

    def read_frame(self) -> Optional[tuple[float, np.ndarray]]:
        return self._impl.read_frame()

    def close(self) -> None:
        self._impl.close()

    def __enter__(self) -> "LinuxVideoReader":
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()


if __name__ == "__main__":
    base_dir = Path(__file__).resolve().parent.parent
    musics_dir = base_dir / "MUSICS"
    for mp4 in sorted(musics_dir.glob("*.mp4")):
        with LinuxVideoReader(str(mp4)) as r:
            print(f"=== {mp4.stem} [{r.backend_name}]: {r.width}x{r.height} @ {r.fps:.3f} fps ===")
            res = r.read_frame()
            if res is not None:
                ts, rgb = res
                print(f"  First frame: ts={ts:.4f}s, shape={rgb.shape}, dtype={rgb.dtype}")
