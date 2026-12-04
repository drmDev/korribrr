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
        data = self.data = open(path, 'rb').read()
        header = struct.unpack_from('<64I', data, 0)
        self.string_offset = header[6]
        method_offset, method_size = header[12], header[13]
        self.methods = [struct.unpack_from('<IiiiiiIHHHH', data, method_offset + index * 36)
                        for index in range(method_size // 36)]
        param_offset, param_size = header[22], header[23]
        self.params = [struct.unpack_from('<IIi', data, param_offset + index * 12)
                       for index in range(param_size // 12)]
        field_offset, field_size = header[24], header[25]
        self.fields = [struct.unpack_from('<IiI', data, field_offset + index * 12)
                       for index in range(field_size // 12)]
        type_offset, type_size = header[40], header[41]
        self.types = []
        for index in range(type_size // 88):
            values = struct.unpack_from('<IIiiiiiIiiiiiiii8HII', data, type_offset + index * 88)
            self.types.append(dict(name=self.string_at(values[0]), ns=self.string_at(values[1]),
                                   fieldStart=values[8], fieldCount=values[18],
                                   methodStart=values[9], methodCount=values[16]))
        image_offset, image_size = header[42], header[43]
        self.images = {}
        for index in range(image_size // 40):
            name, _, type_start, type_count = struct.unpack_from('<IiiI', data, image_offset + index * 40)
            self.images[self.string_at(name)] = (type_start, type_count)

    def string_at(self, index):
        end = self.data.index(b'\0', self.string_offset + index)
        return self.data[self.string_offset + index:end].decode('utf-8', 'replace')

    def type_fields(self, image):
        """{class name: [field names]} for types of image that have no namespace (the game's own classes)."""
        type_start, type_count = self.images[image]
        result = {}
        for type_index in range(type_start, type_start + type_count):
            type_info = self.types[type_index]
            if type_info['ns']:
                continue
            field_names = [self.string_at(self.fields[index][0])
                           for index in range(type_info['fieldStart'], type_info['fieldStart'] + type_info['fieldCount'])
                           if 0 <= index < len(self.fields)]
            result.setdefault(type_info['name'], []).extend(field_names)
        return result

    def image_methods(self, image):
        """name -> list of (method name, param names, token) for every type in image."""
        type_start, type_count = self.images[image]
        result = {}
        for type_index in range(type_start, type_start + type_count):
            type_info = self.types[type_index]
            methods = []
            for method_index in range(type_info['methodStart'], type_info['methodStart'] + type_info['methodCount']):
                method = self.methods[method_index]
                param_names = [self.string_at(self.params[method[4] + index][0]) for index in range(method[10])]
                methods.append((self.string_at(method[0]), param_names, method[6]))
            result.setdefault(type_info['name'], []).extend(methods)
        return result


class Code:
    """GameAssembly.dll as a memory image, with a capstone disassembler."""

    def __init__(self, path):
        self.pe = pefile.PE(path, fast_load=True)
        self.base = self.pe.OPTIONAL_HEADER.ImageBase
        self.image = self.pe.get_memory_mapped_image()
        self.disassembler = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64)
        self.disassembler.detail = False

    def read_u64(self, virtual_address):
        return struct.unpack_from('<Q', self.image, virtual_address - self.base)[0]

    def cstring_addresses(self, text):
        """VAs where the ASCII string text (null terminated) is stored."""
        result, needle, index = [], text.encode() + b'\0', -1
        while True:
            index = self.image.find(needle, index + 1)
            if index < 0:
                return result
            result.append(self.base + index)

    def find_module(self, image_name):
        """Il2CppCodeGenModule for an image: (methodPointerCount, methodPointers)."""
        for string_va in self.cstring_addresses(image_name):
            needle = struct.pack('<Q', string_va)
            index = -1
            while True:
                index = self.image.find(needle, index + 1)
                if index < 0:
                    break
                if index % 8:
                    continue
                count, pointers = struct.unpack_from('<QQ', self.image, index + 8)
                if 0 < count < 500000 and self.base < pointers < self.base + len(self.image):
                    return count, pointers
        raise RuntimeError('module not found: ' + image_name)

    def disasm(self, virtual_address, max_length=0x600):
        offset = virtual_address - self.base
        code_bytes = self.image[offset:offset + max_length]
        result = []
        for instruction in self.disassembler.disasm(code_bytes, virtual_address):
            result.append(instruction)
            if instruction.mnemonic in ('ret', 'int3'):
                break
        return result


def build_index(image='Assembly-CSharp.dll', extra=('UnityEngine.CoreModule.dll',), game_dir=None):
    """Return (meta, code, idx) where idx[class][method] = (native_va, param_names)."""
    game_dir = game_dir or find_game()
    if not game_dir:
        raise RuntimeError('KORRIDOR folder not found (install it via Steam or start the game once)')
    metadata = Meta(os.path.join(game_dir, r'KORRIDOR_Data\il2cpp_data\Metadata\global-metadata.dat'))
    code = Code(os.path.join(game_dir, 'GameAssembly.dll'))
    index = {}
    for image_name in (image,) + tuple(extra):
        _index_image(metadata, code, image_name, index)
    return metadata, code, index


def _index_image(metadata, code, image, index):
    count, pointers = code.find_module(image)
    for class_name, methods in metadata.image_methods(image).items():
        for method_name, param_names, token in methods:
            row_id = (token & 0xFFFFFF) - 1
            if 0 <= row_id < count:
                method_va = code.read_u64(pointers + row_id * 8)
                if method_va:
                    index.setdefault(class_name, {}).setdefault(method_name, (method_va, param_names))
