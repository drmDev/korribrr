"""Class-slot cache: replaces upstream's dump/types.json step with a file built from the game itself.

Derived from linygany1/korridor-helper, tools/memreader.py build_slot_cache() and tools/update_data.py.
The metadata field table is read directly by il2cpp.Meta.type_fields(), so no dump folder is needed.
Read-only on the game. The cache is rebuilt when GameAssembly.dll changes size (game update).
"""
import json
import os
import re

from . import il2cpp
from . import gamepath

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE_DIR = os.path.join(ROOT, 'cache')
CACHE = os.path.join(CACHE_DIR, 'klass_slots.json')
RIP = re.compile(r'^r[a-z0-9]+, (?:qword ptr )?\[rip ([+-]) (0x[0-9a-f]+)\]$')


def build(game_dir=None):
    """Scan Assembly-CSharp method code for global class slots and collect the field table."""
    game_dir = game_dir or gamepath.find()
    if not game_dir:
        raise RuntimeError('KORRIDOR folder not found (install it via Steam or start the game once)')
    metadata_path = os.path.join(game_dir, r'KORRIDOR_Data\il2cpp_data\Metadata\global-metadata.dat')
    if not os.path.isfile(metadata_path):
        raise RuntimeError('KORRIDOR game data is missing: %s' % metadata_path)
    metadata, code, index = il2cpp.build_index(game_dir=game_dir, extra=())
    slots = set()
    for methods in index.values():
        for method_va, _ in methods.values():
            for instruction in code.disasm(method_va, 0x600):
                if instruction.mnemonic in ('mov', 'lea'):
                    match = RIP.match(instruction.op_str)
                    if match:
                        slots.add(instruction.address + instruction.size
                                  + int(match.group(2), 16) * (1 if match.group(1) == '+' else -1))
    return dict(dll_size=os.path.getsize(os.path.join(game_dir, 'GameAssembly.dll')),
                image_base=code.base, slots=sorted(slots),
                fields=metadata.type_fields('Assembly-CSharp.dll'))


def load(game_dir=None):
    """Cached data if it matches the installed GameAssembly.dll, else None."""
    game_dir = game_dir or gamepath.find()
    if not game_dir or not os.path.exists(CACHE):
        return None
    with open(CACHE, encoding='utf-8') as file:
        data = json.load(file)
    if data.get('dll_size') != os.path.getsize(os.path.join(game_dir, 'GameAssembly.dll')):
        return None
    return data


def ensure(game_dir=None):
    """Return cache data, building and saving it first if missing or stale."""
    data = load(game_dir)
    if data is None:
        data = build(game_dir)
        os.makedirs(CACHE_DIR, exist_ok=True)
        with open(CACHE, 'w', encoding='utf-8') as file:
            json.dump(data, file)
    return data
