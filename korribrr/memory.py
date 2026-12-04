"""Read-only memory access to KORRIDOR (IL2CPP) via ReadProcessMemory, plus field lookup.

Derived from linygany1/korridor-helper, tools/memreader.py (trimmed: no heap scan, no
metadata dump dependency; the field table comes from the metadata file itself).
Writes happen only through the pymem handle the callers explicitly use (timescale, gobrr).
"""
import ctypes
import ctypes.wintypes as _wt
import json
import os
import struct
import threading

import pymem
import pymem.process

_RPM = ctypes.windll.kernel32.ReadProcessMemory
_RPM.argtypes = [_wt.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
_RPM.restype = _wt.BOOL
_TLS = threading.local()

KLASS_NAME, KLASS_NS, KLASS_PARENT, KLASS_FIELDS, KLASS_STATICS = 0x10, 0x18, 0x58, 0x80, 0xb8
FI_SIZE = 0x20
TYPE_ATTR_STATIC = 0x10


class Game:
    def __init__(self, slots_cache, process='KORRIDOR.exe'):
        """slots_cache: dict from cache/klass_slots.json (slots, image_base, fields, dll_size)."""
        self.pm = pymem.Pymem(process)
        mod = pymem.process.module_from_name(self.pm.process_handle, 'GameAssembly.dll')
        self.base = mod.lpBaseOfDll
        self.size = mod.SizeOfImage
        self.delta = self.base - slots_cache['image_base']
        self.slots = [s + self.delta for s in slots_cache['slots']]
        self.meta_fields = slots_cache['fields']
        self.klasses = {}
        self.field_cache = {}

    # ------------------------------------------------------------ primitives
    def bytes(self, a, n):
        if not a:
            return None
        if n > 256:
            buf = ctypes.create_string_buffer(n)
        else:
            bufs = getattr(_TLS, 'bufs', None)
            if bufs is None:
                bufs = _TLS.bufs = {}
            buf = bufs.get(n)
            if buf is None:
                buf = bufs[n] = ctypes.create_string_buffer(n)
        if not _RPM(self.pm.process_handle, ctypes.c_void_p(a), buf, n, None):
            return None
        return buf.raw

    def q(self, a):
        b = self.bytes(a, 8)
        return struct.unpack('<Q', b)[0] if b else 0

    def i32(self, a):
        b = self.bytes(a, 4)
        return struct.unpack('<i', b)[0] if b else 0

    def f32(self, a):
        b = self.bytes(a, 4)
        return struct.unpack('<f', b)[0] if b else 0.0

    def u8(self, a):
        b = self.bytes(a, 1)
        return b[0] if b else 0

    def cstr(self, a, n=96):
        b = self.bytes(a, n) if a else None
        return b.split(b'\0')[0].decode('utf-8', 'replace') if b else None

    def mstr(self, a):
        """System.String: length +0x10, UTF-16 chars +0x14."""
        if not a:
            return None
        n = self.i32(a + 0x10)
        if not 0 <= n < 4096:
            return None
        b = self.bytes(a + 0x14, n * 2)
        return b.decode('utf-16-le', 'replace') if b else None

    def array(self, a):
        """Managed array: length +0x18, data +0x20 -> (data_addr, length)."""
        if not a:
            return 0, 0
        n = self.q(a + 0x18)
        return a + 0x20, (n if n < 1_000_000 else 0)

    def list_ptrs(self, a):
        """List<T> of references: _items +0x10, _size +0x18."""
        if not a:
            return []
        items, n = self.q(a + 0x10), self.i32(a + 0x18)
        data, cap = self.array(items)
        n = max(0, min(n, cap))
        b = self.bytes(data, 8 * n) if n else b''
        return list(struct.unpack('<%dQ' % n, b)) if b else []

    # ------------------------------------------------------------ classes
    def find_klasses(self):
        """Scan the cached class slots for initialised classes (cheap; call every few seconds)."""
        lo, hi = self.base, self.base + self.size
        vals = {}
        slots = sorted(self.slots)
        i = 0
        while i < len(slots):
            start = slots[i]
            j = i
            while j + 1 < len(slots) and slots[j + 1] - start < 0x10000:
                j += 1
            blob = self.bytes(start, slots[j] - start + 8)
            if blob:
                for s in slots[i:j + 1]:
                    vals[s] = struct.unpack_from('<Q', blob, s - start)[0]
            i = j + 1
        wanted = set(self.meta_fields)
        for s, k in vals.items():
            if k < 0x10000 or lo <= k < hi or k in self.klasses.values():
                continue
            name = self.cstr(self.q(k + KLASS_NAME), 64)
            if name in wanted and name not in self.klasses:
                ns = self.cstr(self.q(k + KLASS_NS), 64)
                if ns == '':
                    self.klasses[name] = k
        return self.klasses

    def klass(self, name):
        if name not in self.klasses:
            self.find_klasses()
        return self.klasses.get(name)

    def learn(self, obj):
        """Register the class of a live object (object header +0 = Il2CppClass*). Returns its name."""
        k = self.q(obj) if obj else 0
        name = self.cstr(self.q(k + KLASS_NAME), 64) if k else None
        if name and name not in self.klasses:
            self.klasses[name] = k
        return name

    def fields(self, name):
        """{field: (offset, is_static)} for class `name`, including parents' fields."""
        if name in self.field_cache:
            return self.field_cache[name]
        k = self.klass(name)
        out = {}
        while k:
            kname = self.cstr(self.q(k + KLASS_NAME), 64)
            arr = self.q(k + KLASS_FIELDS)
            n = len(self.meta_fields.get(kname, [])) if kname in self.meta_fields else 64
            for i in range(n):
                fi = arr + i * FI_SIZE
                fname = self.cstr(self.q(fi), 96)
                if not fname:
                    break
                tptr = self.q(fi + 8)
                attrs = struct.unpack('<I', self.bytes(tptr + 8, 4) or b'\0\0\0\0')[0]
                out.setdefault(fname, (self.i32(fi + 0x18), bool(attrs & TYPE_ATTR_STATIC)))
            k = self.q(k + KLASS_PARENT)
            if kname in ('MonoBehaviour', 'ScriptableObject', 'Object') or not kname:
                break
        if out:
            self.field_cache[name] = out
        return out

    def static(self, cls, field):
        k = self.klass(cls)
        if not k:
            return 0
        f = self.fields(cls).get(field)
        if not f:
            return 0
        st = self.q(k + KLASS_STATICS)
        return st + f[0] if st else 0

    def off(self, cls, field):
        f = self.fields(cls).get(field)
        return f[0] if f else None

    def ptr(self, obj, cls, field):
        o = self.off(cls, field)
        return self.q(obj + o) if obj and o is not None else 0

    def num(self, obj, cls, field, kind='i'):
        o = self.off(cls, field)
        if not obj or o is None:
            return None
        return {'i': self.i32, 'f': self.f32, 'b': self.u8}[kind](obj + o)


def load_cache(path):
    """Read cache/klass_slots.json, or None if missing."""
    if not os.path.exists(path):
        return None
    with open(path, encoding='utf-8') as f:
        return json.load(f)
