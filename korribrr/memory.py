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
FIELD_INFO_SIZE = 0x20
TYPE_ATTR_STATIC = 0x10


class Game:
    def __init__(self, slots_cache, process='KORRIDOR.exe'):
        """slots_cache: dict from cache/klass_slots.json (slots, image_base, fields, dll_size)."""
        self.pm = pymem.Pymem(process)
        module = pymem.process.module_from_name(self.pm.process_handle, 'GameAssembly.dll')
        self.base = module.lpBaseOfDll
        self.size = module.SizeOfImage
        self.delta = self.base - slots_cache['image_base']
        self.slots = [slot + self.delta for slot in slots_cache['slots']]
        self.meta_fields = slots_cache['fields']
        self.klasses = {}
        self.field_cache = {}

    # ------------------------------------------------------------ primitives
    def read_bytes(self, address, length):
        if not address:
            return None
        if length > 256:
            buffer = ctypes.create_string_buffer(length)
        else:
            buffers = getattr(_TLS, 'buffers', None)
            if buffers is None:
                buffers = _TLS.buffers = {}
            buffer = buffers.get(length)
            if buffer is None:
                buffer = buffers[length] = ctypes.create_string_buffer(length)
        if not _RPM(self.pm.process_handle, ctypes.c_void_p(address), buffer, length, None):
            return None
        return buffer.raw

    def _unpack(self, fmt, address, default):
        data = self.read_bytes(address, struct.calcsize(fmt))
        return struct.unpack(fmt, data)[0] if data else default

    def read_u64(self, address):
        return self._unpack('<Q', address, 0)

    def read_i32(self, address):
        return self._unpack('<i', address, 0)

    def read_f32(self, address):
        return self._unpack('<f', address, 0.0)

    def read_u8(self, address):
        return self._unpack('<B', address, 0)

    def read_cstr(self, address, length=96):
        data = self.read_bytes(address, length) if address else None
        return data.split(b'\0')[0].decode('utf-8', 'replace') if data else None

    def read_string(self, address):
        """System.String: length +0x10, UTF-16 chars +0x14."""
        if not address:
            return None
        length = self.read_i32(address + 0x10)
        if not 0 <= length < 4096:
            return None
        data = self.read_bytes(address + 0x14, length * 2)
        return data.decode('utf-16-le', 'replace') if data else None

    def read_array(self, address):
        """Managed array: length +0x18, data +0x20 -> (data_addr, length)."""
        if not address:
            return 0, 0
        length = self.read_u64(address + 0x18)
        return address + 0x20, (length if length < 1_000_000 else 0)

    def read_list_ptrs(self, address):
        """List<T> of references: _items +0x10, _size +0x18."""
        if not address:
            return []
        items, count = self.read_u64(address + 0x10), self.read_i32(address + 0x18)
        data, capacity = self.read_array(items)
        count = max(0, min(count, capacity))
        raw = self.read_bytes(data, 8 * count) if count else b''
        return list(struct.unpack('<%dQ' % count, raw)) if raw else []

    # ------------------------------------------------------------ classes
    def find_klasses(self):
        """Scan the cached class slots for initialised classes (cheap; call every few seconds)."""
        base_low, base_high = self.base, self.base + self.size
        slot_values = {}
        slots = sorted(self.slots)
        index = 0
        while index < len(slots):
            start = slots[index]
            group_end = index
            while group_end + 1 < len(slots) and slots[group_end + 1] - start < 0x10000:
                group_end += 1
            block = self.read_bytes(start, slots[group_end] - start + 8)
            if block:
                for slot in slots[index:group_end + 1]:
                    slot_values[slot] = struct.unpack_from('<Q', block, slot - start)[0]
            index = group_end + 1
        wanted_names = set(self.meta_fields)
        for slot, klass_ptr in slot_values.items():
            if klass_ptr < 0x10000 or base_low <= klass_ptr < base_high or klass_ptr in self.klasses.values():
                continue
            name = self.read_cstr(self.read_u64(klass_ptr + KLASS_NAME), 64)
            if name in wanted_names and name not in self.klasses:
                namespace = self.read_cstr(self.read_u64(klass_ptr + KLASS_NS), 64)
                if namespace == '':
                    self.klasses[name] = klass_ptr
        return self.klasses

    def klass(self, name):
        if name not in self.klasses:
            self.find_klasses()
        return self.klasses.get(name)

    def learn(self, obj):
        """Register the class of a live object (object header +0 = Il2CppClass*). Returns its name."""
        klass_ptr = self.read_u64(obj) if obj else 0
        name = self.read_cstr(self.read_u64(klass_ptr + KLASS_NAME), 64) if klass_ptr else None
        if name and name not in self.klasses:
            self.klasses[name] = klass_ptr
        return name

    def fields(self, name):
        """{field: (offset, is_static)} for class `name`, including parents' fields."""
        if name in self.field_cache:
            return self.field_cache[name]
        klass_ptr = self.klass(name)
        result = {}
        while klass_ptr:
            klass_name = self.read_cstr(self.read_u64(klass_ptr + KLASS_NAME), 64)
            fields_array = self.read_u64(klass_ptr + KLASS_FIELDS)
            field_count = len(self.meta_fields.get(klass_name, [])) if klass_name in self.meta_fields else 64
            for index in range(field_count):
                field_info = fields_array + index * FIELD_INFO_SIZE
                field_name = self.read_cstr(self.read_u64(field_info), 96)
                if not field_name:
                    break
                type_ptr = self.read_u64(field_info + 8)
                attributes = struct.unpack('<I', self.read_bytes(type_ptr + 8, 4) or b'\0\0\0\0')[0]
                result.setdefault(field_name, (self.read_i32(field_info + 0x18), bool(attributes & TYPE_ATTR_STATIC)))
            klass_ptr = self.read_u64(klass_ptr + KLASS_PARENT)
            if klass_name in ('MonoBehaviour', 'ScriptableObject', 'Object') or not klass_name:
                break
        if result:
            self.field_cache[name] = result
        return result

    def static(self, cls, field):
        klass_ptr = self.klass(cls)
        if not klass_ptr:
            return 0
        field_info = self.fields(cls).get(field)
        if not field_info:
            return 0
        statics = self.read_u64(klass_ptr + KLASS_STATICS)
        return statics + field_info[0] if statics else 0

    def off(self, cls, field):
        field_info = self.fields(cls).get(field)
        return field_info[0] if field_info else None

    def ptr(self, obj, cls, field):
        offset = self.off(cls, field)
        return self.read_u64(obj + offset) if obj and offset is not None else 0

    def num(self, obj, cls, field, kind='i'):
        offset = self.off(cls, field)
        if not obj or offset is None:
            return None
        return {'i': self.read_i32, 'f': self.read_f32, 'b': self.read_u8}[kind](obj + offset)


def load_cache(path):
    """Read cache/klass_slots.json, or None if missing."""
    if not os.path.exists(path):
        return None
    with open(path, encoding='utf-8') as file:
        return json.load(file)
