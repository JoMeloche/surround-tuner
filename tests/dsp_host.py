"""A minimal LADSPA host, so tests can run the sound modes plugin on arrays."""

from __future__ import annotations

import ctypes as C

import numpy as np

CHANNELS = 8
CONTROLS = ("Bypass", "Level", "Level target", "Level boost", "Footsteps", "Dialogue",
            "Night", "Night strength", "Night bass")
DEFAULTS = {"Level target": -22.0, "Level boost": 9.0, "Night strength": 0.5}
FP = C.POINTER(C.c_float)


class Descriptor(C.Structure):
    _fields_ = [
        ("UniqueID", C.c_ulong), ("Label", C.c_char_p), ("Properties", C.c_int),
        ("Name", C.c_char_p), ("Maker", C.c_char_p), ("Copyright", C.c_char_p),
        ("PortCount", C.c_ulong), ("PortDescriptors", C.POINTER(C.c_int)),
        ("PortNames", C.POINTER(C.c_char_p)), ("PortRangeHints", C.c_void_p),
        ("ImplementationData", C.c_void_p),
        ("instantiate", C.CFUNCTYPE(C.c_void_p, C.c_void_p, C.c_ulong)),
        ("connect_port", C.CFUNCTYPE(None, C.c_void_p, C.c_ulong, FP)),
        ("activate", C.CFUNCTYPE(None, C.c_void_p)),
        ("run", C.CFUNCTYPE(None, C.c_void_p, C.c_ulong)),
        ("run_adding", C.c_void_p), ("set_run_adding_gain", C.c_void_p), ("deactivate", C.c_void_p),
        ("cleanup", C.CFUNCTYPE(None, C.c_void_p)),
    ]


class Plugin:
    def __init__(self, path: str, rate: int = 48000) -> None:
        lib = C.CDLL(path)
        lib.ladspa_descriptor.restype = C.POINTER(Descriptor)
        lib.ladspa_descriptor.argtypes = [C.c_ulong]
        ptr = lib.ladspa_descriptor(0)
        self.desc = ptr.contents
        self.rate = rate
        self.handle = self.desc.instantiate(C.cast(ptr, C.c_void_p), rate)
        self.values = {name: C.c_float(DEFAULTS.get(name, 0.0)) for name in CONTROLS}
        for i, name in enumerate(CONTROLS):
            self.desc.connect_port(self.handle, 2 * CHANNELS + i, C.pointer(self.values[name]))
        self.desc.activate(self.handle)

    @property
    def port_names(self) -> list[str]:
        return [self.desc.PortNames[i].decode() for i in range(self.desc.PortCount)]

    def set(self, **values: float) -> "Plugin":
        for name, value in values.items():
            self.values[name.replace("_", " ")].value = value
        return self

    def run(self, x: np.ndarray, block: int = 1024) -> np.ndarray:
        """Process ``x`` (8 × samples) in blocks, as PipeWire would."""
        x = np.ascontiguousarray(x, dtype=np.float32)
        y = np.zeros_like(x)
        for i in range(0, x.shape[1], block):
            n = min(block, x.shape[1] - i)
            for c in range(CHANNELS):
                self.desc.connect_port(self.handle, c, x[c, i:].ctypes.data_as(FP))
                self.desc.connect_port(self.handle, CHANNELS + c, y[c, i:].ctypes.data_as(FP))
            self.desc.run(self.handle, n)
        return y

    def __del__(self) -> None:
        if getattr(self, "handle", None):
            self.desc.cleanup(self.handle)
            self.handle = None
