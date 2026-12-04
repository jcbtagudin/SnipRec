"""WASAPI capture (microphone and system-audio loopback) through raw COM vtables via ctypes.

Every packet carries the QPC time of its first sample, so the written stream is placed on a real
timeline: silent stretches (loopback delivers nothing while nothing plays) become zeros, and the
stream can later be lined up with the video to within a few milliseconds.
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import threading
import time

from . import winapi
from .winapi import GUID, HRESULT

ole32 = ctypes.WinDLL("ole32")
_CoInitializeEx = winapi._proto(ole32, "CoInitializeEx", HRESULT, ctypes.c_void_p, wt.DWORD)
_CoUninitialize = winapi._proto(ole32, "CoUninitialize", None)
_CoCreateInstance = winapi._proto(ole32, "CoCreateInstance", HRESULT, ctypes.POINTER(GUID), ctypes.c_void_p, wt.DWORD,
                                  ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p))
_CoTaskMemFree = winapi._CoTaskMemFree
_PropVariantClear = winapi._proto(ole32, "PropVariantClear", HRESULT, ctypes.c_void_p)

CLSID_MMDeviceEnumerator = GUID("BCDE0395-E52F-467C-8E3D-C4579291692E")
IID_IMMDeviceEnumerator = GUID("A95664D2-9614-4F35-A746-DE8DB63617E6")
IID_IAudioClient = GUID("1CB9AD4C-DBFA-4C32-B178-C2F568A703B2")
IID_IAudioCaptureClient = GUID("C8ADBD64-E71E-48A0-A4DE-185C395CD317")
KSDATAFORMAT_SUBTYPE_IEEE_FLOAT = GUID("00000003-0000-0010-8000-00AA00389B71")
KSDATAFORMAT_SUBTYPE_PCM = GUID("00000001-0000-0010-8000-00AA00389B71")

E_RENDER, E_CAPTURE = 0, 1
CLSCTX_ALL = 23
AUDCLNT_STREAMFLAGS_LOOPBACK = 0x00020000
FLAG_DISCONTINUITY, FLAG_SILENT, FLAG_TIMESTAMP_ERROR = 1, 2, 4
AUDCLNT_S_BUFFER_EMPTY = 0x08890001


class WAVEFORMATEX(ctypes.Structure):
    _pack_ = 1
    _fields_ = [("wFormatTag", wt.WORD), ("nChannels", wt.WORD), ("nSamplesPerSec", wt.DWORD),
                ("nAvgBytesPerSec", wt.DWORD), ("nBlockAlign", wt.WORD), ("wBitsPerSample", wt.WORD),
                ("cbSize", wt.WORD)]


class WAVEFORMATEXTENSIBLE(ctypes.Structure):
    _pack_ = 1
    _fields_ = [("Format", WAVEFORMATEX), ("wValidBitsPerSample", wt.WORD), ("dwChannelMask", wt.DWORD),
                ("SubFormat", GUID)]


class PROPERTYKEY(ctypes.Structure):
    _fields_ = [("fmtid", GUID), ("pid", wt.DWORD)]


class PROPVARIANT(ctypes.Structure):
    _fields_ = [("vt", ctypes.c_ushort), ("r1", ctypes.c_ushort), ("r2", ctypes.c_ushort), ("r3", ctypes.c_ushort),
                ("p", ctypes.c_void_p), ("p2", ctypes.c_void_p)]


PKEY_Device_FriendlyName = PROPERTYKEY(GUID("A45C254E-DF1C-4EFD-8020-67D146A850E0"), 14)


class Com:
    """Minimal COM interface pointer: call vtable slots by index."""

    def __init__(self, ptr: ctypes.c_void_p):
        self.ptr = ptr

    def call(self, index: int, argtypes=(), *args, restype=HRESULT, check=True):
        vtbl = ctypes.cast(self.ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        fn = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(vtbl[index])
        res = fn(self.ptr, *args)
        if check and restype is HRESULT and res < 0:
            raise OSError(f"COM call #{index} failed: HRESULT 0x{res & 0xFFFFFFFF:08X}")
        return res

    def release(self):
        if self.ptr:
            self.call(2, restype=wt.ULONG, check=False)
            self.ptr = None


PP = ctypes.POINTER(ctypes.c_void_p)


def _enumerator() -> Com:
    p = ctypes.c_void_p()
    hr = _CoCreateInstance(ctypes.byref(CLSID_MMDeviceEnumerator), None, CLSCTX_ALL,
                           ctypes.byref(IID_IMMDeviceEnumerator), ctypes.byref(p))
    if hr < 0:
        raise OSError(f"MMDeviceEnumerator unavailable: 0x{hr & 0xFFFFFFFF:08X}")
    return Com(p)


def _device_id(dev: Com) -> str:
    s = ctypes.c_wchar_p()
    dev.call(5, (ctypes.POINTER(ctypes.c_wchar_p),), ctypes.byref(s))
    try:
        return s.value
    finally:
        _CoTaskMemFree(s)


def _device_name(dev: Com) -> str:
    store = ctypes.c_void_p()
    dev.call(4, (wt.DWORD, PP), 0, ctypes.byref(store))  # OpenPropertyStore(STGM_READ)
    store = Com(store)
    pv = PROPVARIANT()
    try:
        store.call(5, (ctypes.POINTER(PROPERTYKEY), ctypes.POINTER(PROPVARIANT)), ctypes.byref(PKEY_Device_FriendlyName),
                   ctypes.byref(pv))
        return ctypes.wstring_at(pv.p) if pv.vt == 31 and pv.p else "Unknown device"  # VT_LPWSTR
    finally:
        _PropVariantClear(ctypes.byref(pv))
        store.release()


def _get_device(enum: Com, flow: int, device_id: str | None) -> Com:
    p = ctypes.c_void_p()
    if device_id:
        try:
            enum.call(5, (wt.LPCWSTR, PP), device_id, ctypes.byref(p))
            return Com(p)
        except OSError:
            pass  # unplugged -> fall back to default
    enum.call(4, (ctypes.c_int, ctypes.c_int, PP), flow, 0, ctypes.byref(p))  # eConsole
    return Com(p)


class _ComThread:
    def __enter__(self):
        _CoInitializeEx(None, 0)  # COINIT_MULTITHREADED
        return self

    def __exit__(self, *exc):
        _CoUninitialize()


def list_devices(flow: int) -> list[tuple[str, str]]:
    """[(device_id, friendly_name)] of active endpoints, default first. flow: E_RENDER or E_CAPTURE."""
    result = []

    def work():
        with _ComThread():
            enum = _enumerator()
            try:
                default_id = None
                try:
                    d = _get_device(enum, flow, None)
                    default_id = _device_id(d)
                    d.release()
                except OSError:
                    pass
                coll = ctypes.c_void_p()
                enum.call(3, (ctypes.c_int, wt.DWORD, PP), flow, 1, ctypes.byref(coll))
                coll = Com(coll)
                n = wt.UINT()
                coll.call(3, (ctypes.POINTER(wt.UINT),), ctypes.byref(n))
                for i in range(n.value):
                    p = ctypes.c_void_p()
                    coll.call(4, (wt.UINT, PP), i, ctypes.byref(p))
                    dev = Com(p)
                    try:
                        result.append((_device_id(dev), _device_name(dev)))
                    finally:
                        dev.release()
                coll.release()
                result.sort(key=lambda t: t[0] != default_id)
            finally:
                enum.release()

    t = threading.Thread(target=work, daemon=True)  # keep COM apartment off the Tk thread
    t.start()
    t.join(5)
    return result


class AudioCapture(threading.Thread):
    """Records one endpoint (mic, or speakers via loopback) to a raw PCM file on a QPC timeline.

    After start(): `ready` is set once the stream runs. `wall0_us` is the wall-clock time of sample 0,
    `rate`, `channels`, `sample_fmt` (FFmpeg raw format name) and `block_align` describe the file.
    """

    GAP_TOLERANCE_S = 0.030   # insert silence when a packet lands this much later than expected
    DRIFT_TOLERANCE_S = 0.060  # drop samples when the stream runs this far ahead of the clock

    def __init__(self, path: str, loopback: bool, device_id: str | None = None, label: str = ""):
        super().__init__(daemon=True, name=f"audio-{label or ('loopback' if loopback else 'mic')}")
        self.path = path
        self.loopback = loopback
        self.device_id = device_id
        self.label = label
        self.ready = threading.Event()
        self.error: str | None = None
        self.device_name = ""
        self.rate = self.channels = self.block_align = 0
        self.sample_fmt = "f32le"
        self.wall0_us = 0.0
        self.frames_written = 0
        self.packets = 0
        self._stop_evt = threading.Event()

    def stop(self, timeout: float = 3.0):
        self._stop_evt.set()
        self.join(timeout)

    # ------------------------------------------------------------------
    def run(self):
        try:
            with _ComThread():
                self._run()
        except Exception as e:  # report to the recorder instead of dying silently
            self.error = f"{type(e).__name__}: {e}"
        finally:
            self.ready.set()

    def _run(self):
        enum = _enumerator()
        dev = client = capture = None
        fmt_ptr = ctypes.POINTER(WAVEFORMATEX)()
        try:
            dev = _get_device(enum, E_RENDER if self.loopback else E_CAPTURE, self.device_id)
            self.device_name = _device_name(dev)
            p = ctypes.c_void_p()
            dev.call(3, (ctypes.POINTER(GUID), wt.DWORD, ctypes.c_void_p, PP),
                     ctypes.byref(IID_IAudioClient), CLSCTX_ALL, None, ctypes.byref(p))
            client = Com(p)
            client.call(8, (ctypes.POINTER(ctypes.POINTER(WAVEFORMATEX)),), ctypes.byref(fmt_ptr))  # GetMixFormat
            wf = fmt_ptr.contents
            self.rate, self.channels, self.block_align = wf.nSamplesPerSec, wf.nChannels, wf.nBlockAlign
            bits = wf.wBitsPerSample
            is_float = wf.wFormatTag == 3
            if wf.wFormatTag == 0xFFFE:
                ext = ctypes.cast(fmt_ptr, ctypes.POINTER(WAVEFORMATEXTENSIBLE)).contents
                is_float = ext.SubFormat == KSDATAFORMAT_SUBTYPE_IEEE_FLOAT
            if is_float and bits == 32:
                self.sample_fmt = "f32le"
            elif not is_float and bits in (16, 24, 32):
                self.sample_fmt = {16: "s16le", 24: "s24le", 32: "s32le"}[bits]
            else:
                raise OSError(f"unsupported mix format ({bits}-bit, float={is_float})")

            flags = AUDCLNT_STREAMFLAGS_LOOPBACK if self.loopback else 0
            client.call(3, (ctypes.c_int, wt.DWORD, ctypes.c_longlong, ctypes.c_longlong,
                            ctypes.POINTER(WAVEFORMATEX), ctypes.c_void_p),
                        0, flags, 10_000_000, 0, fmt_ptr, None)  # shared mode, 1 s buffer
            p = ctypes.c_void_p()
            client.call(14, (ctypes.POINTER(GUID), PP), ctypes.byref(IID_IAudioCaptureClient), ctypes.byref(p))
            capture = Com(p)
            self._loop(client, capture)
        finally:
            if fmt_ptr:
                _CoTaskMemFree(fmt_ptr)
            for obj in (capture, client, dev, enum):
                if obj is not None:
                    obj.release()

    def _loop(self, client: Com, capture: Com):
        rate, ba = self.rate, self.block_align
        gap_tol = int(self.GAP_TOLERANCE_S * rate)
        drift_tol = int(self.DRIFT_TOLERANCE_S * rate)
        offset_us = winapi.qpc_to_wall_offset_us()

        data = ctypes.POINTER(ctypes.c_ubyte)()
        nframes, bflags = wt.UINT(), wt.DWORD()
        devpos, qpcpos = ctypes.c_uint64(), ctypes.c_uint64()
        npacket = wt.UINT()
        get_buffer_args = (ctypes.POINTER(ctypes.POINTER(ctypes.c_ubyte)), ctypes.POINTER(wt.UINT),
                           ctypes.POINTER(wt.DWORD), ctypes.POINTER(ctypes.c_uint64), ctypes.POINTER(ctypes.c_uint64))

        with open(self.path, "wb", buffering=1 << 20) as f:
            client.call(10)  # Start
            start_qpc = winapi.qpc_100ns()
            self.wall0_us = start_qpc / 10.0 + offset_us
            self.ready.set()
            written = 0
            zero_chunk = bytes(ba * 4800)

            def write_zeros(frames):
                nonlocal written
                remaining = frames * ba
                while remaining > 0:
                    n = min(remaining, len(zero_chunk))
                    f.write(zero_chunk[:n])
                    remaining -= n
                written += frames

            stopping = False
            while True:
                if self._stop_evt.is_set():
                    stopping = True
                while True:
                    capture.call(5, (ctypes.POINTER(wt.UINT),), ctypes.byref(npacket))  # GetNextPacketSize
                    if npacket.value == 0:
                        break
                    hr = capture.call(3, get_buffer_args, ctypes.byref(data), ctypes.byref(nframes), ctypes.byref(bflags),
                                      ctypes.byref(devpos), ctypes.byref(qpcpos))
                    if hr == AUDCLNT_S_BUFFER_EMPTY:
                        break
                    n = nframes.value
                    skip = 0
                    if not (bflags.value & FLAG_TIMESTAMP_ERROR) and qpcpos.value:
                        expected = round((qpcpos.value - start_qpc) * rate / 10_000_000)
                        if expected > written and (self.packets == 0 or expected - written > gap_tol):
                            write_zeros(expected - written)
                        elif written - expected > drift_tol:
                            skip = min(n, written - expected)
                    if n > skip:
                        if bflags.value & FLAG_SILENT:
                            write_zeros(n - skip)
                        else:
                            f.write(ctypes.string_at(ctypes.addressof(data.contents) + skip * ba, (n - skip) * ba))
                            written += n - skip
                    capture.call(4, (wt.UINT,), n)  # ReleaseBuffer
                    self.packets += 1
                    self.frames_written = written
                if stopping:
                    break
                time.sleep(0.004)
            # pad to "now" so the file covers the whole session even if the tail was silent
            expected_end = round((winapi.qpc_100ns() - start_qpc) * rate / 10_000_000)
            if expected_end > written:
                write_zeros(expected_end - written)
            self.frames_written = written
            client.call(11, check=False)  # Stop
