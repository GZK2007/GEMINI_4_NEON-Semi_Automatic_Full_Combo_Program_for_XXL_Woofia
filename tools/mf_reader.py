import ctypes
from ctypes import wintypes
import numpy as np

ole32 = ctypes.oledll.ole32
mfplat = ctypes.windll.mfplat
mfreadwrite = ctypes.windll.mfreadwrite


class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]

    @classmethod
    def from_str(cls, s):
        s = s.strip("{}")
        parts = s.split("-")
        d1 = int(parts[0], 16)
        d2 = int(parts[1], 16)
        d3 = int(parts[2], 16)
        b = bytes.fromhex(parts[3] + parts[4])
        return cls(d1, d2, d3, (ctypes.c_ubyte * 8)(*b))


MF_MT_MAJOR_TYPE = GUID.from_str("48eba18e-f8c9-4687-bf11-0a74c9f96a8f")
MF_MT_SUBTYPE = GUID.from_str("f7e34c9a-42e8-4714-b74b-cb29d72c35e5")
MF_MT_FRAME_SIZE = GUID.from_str("1652c33d-d6b2-4012-b834-72030849a37d")
MF_MT_FRAME_RATE = GUID.from_str("c459a2e8-3d2c-4e44-b132-fee5156c7bb0")
MF_MT_DEFAULT_STRIDE = GUID.from_str("644b4e48-1e02-4516-b0eb-c01ca9d49ac6")
MF_SOURCE_READER_ENABLE_VIDEO_PROCESSING = GUID.from_str("fb394f3d-ccf1-42ee-bbb3-32b07c6d784d")

MFMediaType_Video = GUID.from_str("73646976-0000-0010-8000-00aa00389b71")
MFVideoFormat_NV12 = GUID.from_str("3231564e-0000-0010-8000-00aa00389b71")
MFVideoFormat_RGB32 = GUID.from_str("00000016-0000-0010-8000-00aa00389b71")

MF_VERSION = 0x00020070
MF_SOURCE_READER_FIRST_VIDEO_STREAM = 0xFFFFFFFC
MF_SOURCE_READERF_ENDOFSTREAM = 0x00000002


def _vtable_func(ptr, index, restype, *argtypes):
    vtable = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
    fn_type = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)
    return fn_type(vtable[index])


def com_release(ptr):
    if ptr:
        _vtable_func(ptr, 2, wintypes.ULONG)(ptr)


def check_hr(hr, msg=""):
    if hr < 0:
        raise OSError(f"HRESULT 0x{hr & 0xFFFFFFFF:08X}: {msg}")


def nv12_to_rgb(raw_bytes, width, height, stride=None):
    """Fast vectorized NV12 -> RGB uint8 conversion with automatic macroblock padding detection."""
    arr = np.frombuffer(raw_bytes, dtype=np.uint8)
    n = len(arr)
    aligned_h = height
    if stride is None or stride * height * 3 // 2 != n:
        # Try standard 16/32/64 macroblock alignments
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
    uv_plane = arr[uv_offset : uv_offset + (aligned_h // 2) * stride].reshape((aligned_h // 2, stride))[: height // 2, :width]
    u = uv_plane[:, 0::2].repeat(2, axis=0).repeat(2, axis=1).astype(np.float32) - 128.0
    v = uv_plane[:, 1::2].repeat(2, axis=0).repeat(2, axis=1).astype(np.float32) - 128.0
    y = y_plane - 16.0
    r = 1.164 * y + 1.596 * v
    g = 1.164 * y - 0.392 * u - 0.813 * v
    b = 1.164 * y + 2.017 * u
    rgb = np.stack([r, g, b], axis=-1)
    return np.clip(rgb, 0, 255).astype(np.uint8)


class MFVideoReader:
    def __init__(self, path):
        ole32.CoInitializeEx(None, 0)
        check_hr(mfplat.MFStartup(MF_VERSION, 0), "MFStartup")

        self.reader = ctypes.c_void_p()
        hr = mfreadwrite.MFCreateSourceReaderFromURL(
            ctypes.c_wchar_p(path), None, ctypes.byref(self.reader)
        )
        check_hr(hr, "MFCreateSourceReaderFromURL")

        # Configure output media type to NV12 (natively supported by H.264 decoder)
        mt = ctypes.c_void_p()
        check_hr(mfplat.MFCreateMediaType(ctypes.byref(mt)), "MFCreateMediaType")
        set_guid = _vtable_func(mt, 24, ctypes.c_long, ctypes.POINTER(GUID), ctypes.POINTER(GUID))
        check_hr(set_guid(mt, ctypes.byref(MF_MT_MAJOR_TYPE), ctypes.byref(MFMediaType_Video)), "SetMajor")
        check_hr(set_guid(mt, ctypes.byref(MF_MT_SUBTYPE), ctypes.byref(MFVideoFormat_NV12)), "SetSubtype")

        set_cur_mt = _vtable_func(
            self.reader, 7, ctypes.c_long, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p
        )
        check_hr(set_cur_mt(self.reader, MF_SOURCE_READER_FIRST_VIDEO_STREAM, None, mt), "SetCurrentMediaType")
        com_release(mt)

        cur_mt = ctypes.c_void_p()
        get_cur_mt = _vtable_func(
            self.reader, 6, ctypes.c_long, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p)
        )
        check_hr(get_cur_mt(self.reader, MF_SOURCE_READER_FIRST_VIDEO_STREAM, ctypes.byref(cur_mt)), "GetCurrentMediaType")

        get_u64 = _vtable_func(cur_mt, 8, ctypes.c_long, ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_uint64))
        get_u32 = _vtable_func(cur_mt, 7, ctypes.c_long, ctypes.POINTER(GUID), ctypes.POINTER(wintypes.UINT))

        frame_size = ctypes.c_uint64()
        check_hr(get_u64(cur_mt, ctypes.byref(MF_MT_FRAME_SIZE), ctypes.byref(frame_size)), "GetFrameSize")
        self.width = (frame_size.value >> 32) & 0xFFFFFFFF
        self.height = frame_size.value & 0xFFFFFFFF

        frame_rate = ctypes.c_uint64()
        hr = get_u64(cur_mt, ctypes.byref(MF_MT_FRAME_RATE), ctypes.byref(frame_rate))
        if hr >= 0 and (frame_rate.value & 0xFFFFFFFF) > 0:
            self.fps = ((frame_rate.value >> 32) & 0xFFFFFFFF) / (frame_rate.value & 0xFFFFFFFF)
        else:
            self.fps = 30.0

        stride_u32 = wintypes.UINT()
        hr = get_u32(cur_mt, ctypes.byref(MF_MT_DEFAULT_STRIDE), ctypes.byref(stride_u32))
        if hr >= 0:
            self.stride = ctypes.c_int32(stride_u32.value).value
        else:
            self.stride = self.width

        com_release(cur_mt)

        self._read_sample = _vtable_func(
            self.reader,
            9,
            ctypes.c_long,
            wintypes.DWORD,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
            ctypes.POINTER(wintypes.DWORD),
            ctypes.POINTER(ctypes.c_int64),
            ctypes.POINTER(ctypes.c_void_p),
        )

    def read_nv12(self):
        """Returns (timestamp_sec, raw_nv12_bytes) or None at EOF."""
        actual_stream = wintypes.DWORD()
        flags = wintypes.DWORD()
        ts = ctypes.c_int64()
        sample = ctypes.c_void_p()

        while True:
            hr = self._read_sample(
                self.reader,
                MF_SOURCE_READER_FIRST_VIDEO_STREAM,
                0,
                ctypes.byref(actual_stream),
                ctypes.byref(flags),
                ctypes.byref(ts),
                ctypes.byref(sample),
            )
            check_hr(hr, "ReadSample")
            if flags.value & MF_SOURCE_READERF_ENDOFSTREAM:
                if sample.value:
                    com_release(sample)
                return None
            if not sample.value:
                continue

            conv = _vtable_func(sample, 41, ctypes.c_long, ctypes.POINTER(ctypes.c_void_p))
            buf = ctypes.c_void_p()
            check_hr(conv(sample, ctypes.byref(buf)), "ConvertToContiguousBuffer")

            lock = _vtable_func(
                buf, 3, ctypes.c_long,
                ctypes.POINTER(ctypes.POINTER(ctypes.c_ubyte)),
                ctypes.POINTER(wintypes.DWORD),
                ctypes.POINTER(wintypes.DWORD),
            )
            unlock = _vtable_func(buf, 4, ctypes.c_long)

            data_ptr = ctypes.POINTER(ctypes.c_ubyte)()
            max_len = wintypes.DWORD()
            cur_len = wintypes.DWORD()
            check_hr(lock(buf, ctypes.byref(data_ptr), ctypes.byref(max_len), ctypes.byref(cur_len)), "Lock")

            raw = ctypes.string_at(data_ptr, cur_len.value)
            unlock(buf)
            com_release(buf)
            com_release(sample)
            return ts.value / 1e7, raw

    def read_frame(self):
        res = self.read_nv12()
        if res is None:
            return None
        ts, raw = res
        return ts, nv12_to_rgb(raw, self.width, self.height, abs(self.stride))

    def close(self):
        if getattr(self, "reader", None):
            com_release(self.reader)
            self.reader = None
        mfplat.MFShutdown()


if __name__ == "__main__":
    import os, glob
    from PIL import Image

    out_dir = r"E:\XXL_AUTO_AP_DEVELOP\.tmp\frames"
    os.makedirs(out_dir, exist_ok=True)
    for mp4 in sorted(glob.glob(r"E:\XXL_AUTO_AP_DEVELOP\MUSICS\*.mp4")):
        name = os.path.splitext(os.path.basename(mp4))[0]
        r = MFVideoReader(mp4)
        print(f"=== {name}: {r.width}x{r.height} @ {r.fps:.3f} fps, stride={r.stride} ===")
        targets = {int(t * r.fps) for t in (5, 15, 30, 50, 80)}
        max_f = max(targets)
        idx = 0
        while idx <= max_f:
            res = r.read_nv12()
            if res is None:
                break
            ts, raw = res
            if idx in targets:
                rgb = nv12_to_rgb(raw, r.width, r.height, abs(r.stride))
                im = Image.fromarray(rgb)
                im.thumbnail((540, 960))
                out = os.path.join(out_dir, f"{name}_f{idx:04d}_{ts:.2f}s.png")
                im.save(out)
                print(f"  Saved {out} (ts={ts:.4f}s)")
            idx += 1
        r.close()
