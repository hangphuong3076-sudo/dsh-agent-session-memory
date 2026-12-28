"""Windows x64 MiniLM CPU backend for the pinned ONNX Runtime 1.23.2 DLL.

Indices are zero-based fields in the public OrtApi struct (Microsoft, MIT).
https://github.com/microsoft/onnxruntime/blob/v1.23.2/include/onnxruntime/core/session/onnxruntime_c_api.h
Header blob 8561de9c8c3b9e5d2e508831ae6905c0afbbfb35. Recheck slots, signatures,
DLL hash and embedding parity together before updating the runtime.
"""
import ctypes as c
from functools import lru_cache
import hashlib
from contextlib import ExitStack
from pathlib import Path
import os
from threading import Lock
from types import SimpleNamespace
from weakref import finalize

import numpy as np

DLL_SHA = "c23ac24e40ef4f94201d2b9265482ec211a28dfbf2c480273de35db97a38adbb"
MODEL_SHA = "66fc00f5f29afcaff34092e1bdd20008ca3918265a82fb9695a551e510cc4ebc"
INPUTS = (b"input_ids", b"attention_mask", b"token_type_ids")
OUTPUT = b"last_hidden_state"
API_VERSION = 23
P, I, B, Z = c.c_void_p, c.c_int, c.c_char_p, c.c_size_t
PP, PB, PI64 = c.POINTER(P), c.POINTER(B), c.POINTER(c.c_int64)
CALL = getattr(c, 'WINFUNCTYPE', c.CFUNCTYPE)


class ApiBase(c.Structure):
    _fields_ = [("get_api", CALL(PP, c.c_uint32)), ("get_version", CALL(B))]


def _pinned(path, expected):
    path = Path(path).resolve(strict=True)
    with path.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != expected:
            raise ValueError("reject unverified " + path.name)
    # Deep CLI-managed plugin directories can exceed MAX_PATH even on a default installation.
    return _windows_path(str(path))


def _windows_path(path):
    if len(path) < 240 or path.startswith('\\\\?\\'):
        return path
    if path.startswith('\\\\'):
        return '\\\\?\\UNC\\' + path[2:]
    return '\\\\?\\' + path


class _API:
    def __init__(self, dll):
        if os.name != "nt" or c.sizeof(P) != 8:
            raise OSError("requires Windows x64")
        # LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR | LOAD_LIBRARY_SEARCH_SYSTEM32
        self.dll = c.WinDLL(_pinned(dll, DLL_SHA), winmode=0x100 | 0x800)
        get = self.dll.OrtGetApiBase
        get.argtypes, get.restype = [], c.POINTER(ApiBase)
        base = get().contents
        self.version = base.get_version().decode("ascii")
        if self.version != "1.23.2":
            raise OSError("unexpected ORT version")
        api = base.get_api(API_VERSION)
        if not api:
            raise OSError("ORT API 23 unavailable")

        def bind(slot, result, *args):
            return CALL(result, *args)(api[slot])

        self.GetErrorMessage = bind(2, B, P)
        self.ReleaseStatus = bind(93, None, P)
        self.ReleaseEnv = bind(92, None, P)
        self.ReleaseMemoryInfo = bind(94, None, P)
        self.ReleaseSession = bind(95, None, P)
        self.ReleaseValue = bind(96, None, P)
        self.ReleaseSessionOptions = bind(100, None, P)
        self.CreateEnv = bind(3, P, I, B, PP)
        self.DisableTelemetryEvents = bind(6, P, P)
        self.CreateSession = bind(7, P, P, c.c_wchar_p, P, PP)
        self.Run = bind(9, P, P, P, PB, PP, Z, PB, Z, PP)
        self.CreateSessionOptions = bind(10, P, PP)
        self.SetIntraOpNumThreads = bind(24, P, P, I)
        self.SetInterOpNumThreads = bind(25, P, P, I)
        self.CreateTensorWithDataAsOrtValue = bind(49, P, P, P, Z, PI64, Z, I, PP)
        self.CreateCpuMemoryInfo = bind(69, P, I, I, PP)

    def check(self, status):
        if status:
            try:
                raise RuntimeError(self.GetErrorMessage(status).decode("utf-8", errors="replace"))
            finally:
                self.ReleaseStatus(status)

    def make(self, stack, create, release, *args):
        obj = P()
        self.check(create(*args, c.byref(obj)))
        if not obj.value:
            raise RuntimeError("ORT returned no handle")
        stack.callback(release, obj)
        return obj


@lru_cache(maxsize=1)
def runtime(dll):
    return _API(dll)


class MiniLMSession:
    """Only the two methods consumed by the plugin. Reusable session, explicit close."""
    def __init__(self, dll, model):
        path = _pinned(model, MODEL_SHA)
        api = self.api = runtime(dll)
        self._lock = Lock()
        with ExitStack() as handles:
            env = api.make(handles, api.CreateEnv, api.ReleaseEnv, 2, b"MiniLM")
            api.check(api.DisableTelemetryEvents(env))
            self._memory = api.make(handles, api.CreateCpuMemoryInfo, api.ReleaseMemoryInfo, 1, 0)
            with ExitStack() as temporary:
                opt = api.make(temporary, api.CreateSessionOptions, api.ReleaseSessionOptions)
                api.check(api.SetIntraOpNumThreads(opt, min(4, os.cpu_count() or 1)))
                api.check(api.SetInterOpNumThreads(opt, 1))
                self._session = api.make(handles, api.CreateSession, api.ReleaseSession, env, path, opt)
            self._release = finalize(self, handles.pop_all().close)

    def get_inputs(self):
        return [SimpleNamespace(name=name.decode("ascii")) for name in INPUTS]

    def run(self, names, feed):
        if names is not None or set(feed) != {key.decode("ascii") for key in INPUTS}:
            raise ValueError("only MiniLM inputs and the full output are supported")
        arrays = [np.require(feed[key.decode("ascii")], requirements=["C", "A", "W", "E"]) for key in INPUTS]
        shape = arrays[0].shape
        if (len(shape) != 2 or shape[0] < 1 or not 1 <= shape[1] <= 128 or
                any(a.shape != shape or a.dtype != np.int64 for a in arrays)):
            raise ValueError("expected matching [batch, tokens] int64 inputs")
        # Fixed output width verified for the pinned graph. Tensor handles wrap NumPy-owned
        # buffers. ORT validates the output type and shape, and never owns the data pointers.
        out = np.empty((*shape, 384), dtype=np.float32)
        api = self.api
        with self._lock, ExitStack() as handles:
            if not self._release.alive:
                raise RuntimeError("session closed")

            def wrap(a, datatype):
                dims = (c.c_int64 * a.ndim)(*a.shape)
                return api.make(handles, api.CreateTensorWithDataAsOrtValue, api.ReleaseValue, self._memory,
                                a.ctypes.data, a.nbytes, dims, a.ndim, datatype)

            inputs = (P * 3)(*(wrap(a, 7) for a in arrays))
            tensor = wrap(out, 1)
            outputs = (P * 1)(tensor)
            api.check(api.Run(self._session, None, (B * 3)(*INPUTS), inputs, 3,
                              (B * 1)(OUTPUT), 1, outputs))
            if outputs[0] != tensor.value:
                if outputs[0]:
                    api.ReleaseValue(outputs[0])
                raise RuntimeError("ORT replaced a preallocated output")
        return [out]

    def close(self):
        with self._lock:
            self._release()
