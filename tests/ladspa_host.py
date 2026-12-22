"""A minimal LADSPA host, to run the microphone plugin on audio in tests."""

from __future__ import annotations

import ctypes as C

import numpy as np

_F = C.POINTER(C.c_float)


class _Descriptor(C.Structure):
    _fields_ = [
        ("UniqueID", C.c_ulong), ("Label", C.c_char_p), ("Properties", C.c_int),
        ("Name", C.c_char_p), ("Maker", C.c_char_p), ("Copyright", C.c_char_p),
        ("PortCount", C.c_ulong), ("PortDescriptors", C.POINTER(C.c_int)),
        ("PortNames", C.POINTER(C.c_char_p)), ("PortRangeHints", C.c_void_p),
        ("ImplementationData", C.c_void_p),
        ("instantiate", C.CFUNCTYPE(C.c_void_p, C.c_void_p, C.c_ulong)),
        ("connect_port", C.CFUNCTYPE(None, C.c_void_p, C.c_ulong, _F)),
        ("activate", C.CFUNCTYPE(None, C.c_void_p)),
        ("run", C.CFUNCTYPE(None, C.c_void_p, C.c_ulong)),
        ("run_adding", C.c_void_p), ("set_run_adding_gain", C.c_void_p),
        ("deactivate", C.c_void_p),
        ("cleanup", C.CFUNCTYPE(None, C.c_void_p)),
    ]


class Plugin:
    def __init__(self, path: str) -> None:
        self._lib = C.CDLL(path)
        self._lib.ladspa_descriptor.restype = C.POINTER(_Descriptor)
        self._lib.ladspa_descriptor.argtypes = [C.c_ulong]
        self.desc = self._lib.ladspa_descriptor(0).contents
        self.label = self.desc.Label.decode()
        self.ports = [self.desc.PortNames[i].decode() for i in range(self.desc.PortCount)]

    def process(self, audio: np.ndarray, controls: dict[str, float], block: int = 256,
                rate: int = 48000) -> np.ndarray:
        d = self.desc
        handle = d.instantiate(C.addressof(d), rate)
        if not handle:
            raise RuntimeError("the plugin refused to start")
        x = np.ascontiguousarray(audio, dtype=np.float32)
        y = np.zeros_like(x)
        values = {}
        for i, name in enumerate(self.ports[2:], start=2):
            values[name] = C.c_float(controls.get(name, 0.0))
            d.connect_port(handle, i, C.byref(values[name]))
        d.activate(handle)
        for start in range(0, len(x), block):
            n = min(block, len(x) - start)
            d.connect_port(handle, 0, C.cast(x.ctypes.data + 4 * start, _F))
            d.connect_port(handle, 1, C.cast(y.ctypes.data + 4 * start, _F))
            d.run(handle, n)
        d.cleanup(handle)
        return y
