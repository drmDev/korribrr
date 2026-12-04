"""IL2CPP method lookup: map managed method names to native code in GameAssembly.dll.

Derived from linygany1/korridor-helper, tools/il2cpp_code.py (trimmed to the lookup
used by the time-scale finder: Meta, Code, build_index). Read-only.
"""
import os
import struct

import capstone
import pefile

from .gamepath import find as find_game


class Meta:
    """Reads global-metadata.dat (IL2CPP v31) for method names and parameter names."""

    def __init__(self, path):
        d = self.d = open(path, 'rb').read()
        h = struct.unpack_from('<64I', d, 0)
        self.str_off = h[6]
        m_off, m_size = h[12], h[13]
        self.methods = [struct.unpack_from('<IiiiiiIHHHH', d, m_off + i * 36) for i in range(m_size // 36)]
        p_off, p_size = h[22], h[23]
        self.params = [struct.unpack_from('<IIi', d, p_off + i * 12) for i in range(p_size // 12)]
        f_off, f_size = h[24], h[25]
        self.fields = [struct.unpack_from('<IiI', d, f_off + i * 12) for i in range(f_size // 12)]
        t_off, t_size = h[40], h[41]
        self.types = []
        for i in range(t_size // 88):
            v = struct.unpack_from('<IIiiiiiIiiiiiiii8HII', d, t_off + i * 88)
            self.types.append(dict(name=self.s(v[0]), ns=self.s(v[1]), fieldStart=v[8], fieldCount=v[18],
                                   methodStart=v[9], methodCount=v[16]))
        i_off, i_size = h[42], h[43]
        self.images = {}
        for i in range(i_size // 40):
            nm, _, ts, tc = struct.unpack_from('<IiiI', d, i_off + i * 40)
            self.images[self.s(nm)] = (ts, tc)

    def s(self, idx):
        e = self.d.index(b'\0', self.str_off + idx)
        return self.d[self.str_off + idx:e].decode('utf-8', 'replace')

    def type_fields(self, image):
        """{class name: [field names]} for types of image that have no namespace (the game's own classes)."""
        ts, tc = self.images[image]
        out = {}
        for t in range(ts, ts + tc):
            ty = self.types[t]
            if ty['ns']:
                continue
            names = [self.s(self.fields[i][0]) for i in range(ty['fieldStart'], ty['fieldStart'] + ty['fieldCount'])
                     if 0 <= i < len(self.fields)]
            out.setdefault(ty['name'], []).extend(names)
        return out

    def image_methods(self, image):
        """name -> list of (method name, param names, token) for every type in image."""
        ts, tc = self.images[image]
        out = {}
        for t in range(ts, ts + tc):
            ty = self.types[t]
            lst = []
            for mi in range(ty['methodStart'], ty['methodStart'] + ty['methodCount']):
                m = self.methods[mi]
                pn = [self.s(self.params[m[4] + j][0]) for j in range(m[10])]
                lst.append((self.s(m[0]), pn, m[6]))
            out.setdefault(ty['name'], []).extend(lst)
        return out


class Code:
    """GameAssembly.dll as a memory image, with a capstone disassembler."""

    def __init__(self, path):
        self.pe = pefile.PE(path, fast_load=True)
        self.base = self.pe.OPTIONAL_HEADER.ImageBase
        self.img = self.pe.get_memory_mapped_image()
        self.cs = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64)
        self.cs.detail = False

    def q(self, va):
        return struct.unpack_from('<Q', self.img, va - self.base)[0]

    def cstr_va(self, s):
        """VAs where the ASCII string s (null terminated) is stored."""
        out, b, i = [], s.encode() + b'\0', -1
        while True:
            i = self.img.find(b, i + 1)
            if i < 0:
                return out
            out.append(self.base + i)

    def find_module(self, image_name):
        """Il2CppCodeGenModule for an image: (methodPointerCount, methodPointers)."""
        for sva in self.cstr_va(image_name):
            needle = struct.pack('<Q', sva)
            i = -1
            while True:
                i = self.img.find(needle, i + 1)
                if i < 0:
                    break
                if i % 8:
                    continue
                cnt, ptrs = struct.unpack_from('<QQ', self.img, i + 8)
                if 0 < cnt < 500000 and self.base < ptrs < self.base + len(self.img):
                    return cnt, ptrs
        raise RuntimeError('module not found: ' + image_name)

    def disasm(self, va, max_len=0x600):
        off = va - self.base
        code = self.img[off:off + max_len]
        out = []
        for ins in self.cs.disasm(code, va):
            out.append(ins)
            if ins.mnemonic in ('ret', 'int3'):
                break
        return out


def build_index(image='Assembly-CSharp.dll', extra=('UnityEngine.CoreModule.dll',), game_dir=None):
    """Return (meta, code, idx) where idx[class][method] = (native_va, param_names)."""
    game_dir = game_dir or find_game()
    if not game_dir:
        raise RuntimeError('KORRIDOR folder not found (start the game first)')
    meta = Meta(os.path.join(game_dir, r'KORRIDOR_Data\il2cpp_data\Metadata\global-metadata.dat'))
    code = Code(os.path.join(game_dir, 'GameAssembly.dll'))
    idx = {}
    for img in (image,) + tuple(extra):
        _index_image(meta, code, img, idx)
    return meta, code, idx


def _index_image(meta, code, image, idx):
    cnt, ptrs = code.find_module(image)
    for cls, lst in meta.image_methods(image).items():
        for name, pn, token in lst:
            rid = (token & 0xFFFFFF) - 1
            if 0 <= rid < cnt:
                va = code.q(ptrs + rid * 8)
                if va:
                    idx.setdefault(cls, {}).setdefault(name, (va, pn))
