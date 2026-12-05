"""Player base movement speed (PlayerSettings.baseSpeed) finder and writer.

Address discovery (no hardcoded addresses):
  Player.Speed: `mov rax, [rip+SLOT]` (R class) -> `mov rax, [rax+0xb8]` (statics)
                -> `mov rcx, [rax+STATIC_OFF]` (PlayerSettings instance)
                -> `movss xmm, [rcx+BASE_OFF]` (baseSpeed)
"""
import re
import struct

try:
    import capstone
except ImportError:
    capstone = None

RIP = re.compile(r'\[rip ([+-]) (0x[0-9a-f]+)\]')
STATIC_LOAD = re.compile(r'rcx, qword ptr \[rax \+ (0x[0-9a-f]+)\]')
BASE_LOAD = re.compile(r'xmm\d+, dword ptr \[rcx \+ (0x[0-9a-f]+)\]')
KLASS_STATICS = 0xb8


def _rip_target(instruction):
    match = RIP.search(instruction.op_str)
    return instruction.address + instruction.size + int(match.group(2), 16) * (1 if match.group(1) == '+' else -1) if match else None


def _parse_layout(instructions):
    """Return (class_slot, static_offset, base_offset) from Player.Speed's prologue."""
    class_slot = next((_rip_target(instruction) for instruction in instructions
                       if instruction.mnemonic == 'mov' and instruction.op_str.startswith('rax, qword ptr [rip')), None)
    static_offset = next((int(match.group(1), 16) for instruction in instructions
                          for match in [STATIC_LOAD.match(instruction.op_str)]
                          if instruction.mnemonic == 'mov' and match), None)
    base_offset = next((int(match.group(1), 16) for instruction in instructions
                        for match in [BASE_LOAD.match(instruction.op_str)]
                        if instruction.mnemonic == 'movss' and match), None)
    return class_slot, static_offset, base_offset


def settings_pointer(game, code_index, disassembler):
    """PlayerSettings instance pointer and baseSpeed offset from Player.Speed's prologue.

    Returns (settings_ptr, base_offset); either is None when the layout is not recognised or
    PlayerSettings is not loaded yet.
    """
    method_va = code_index['Player']['Speed'][0] + game.delta
    data = game.read_bytes(method_va, 0x120)
    instructions = list(disassembler.disasm(data, method_va)) if data else []
    class_slot, static_offset, base_offset = _parse_layout(instructions)
    if not class_slot or static_offset is None:
        return None, None
    klass = game.read_u64(class_slot)
    statics = game.read_u64(klass + KLASS_STATICS)
    return game.read_u64(statics + static_offset) or None, base_offset


class PlayerSpeed:
    def __init__(self, game, code_index=None):
        """game: memory reader with .read_bytes(), .read_u64(), .pm, .delta. code_index: optional il2cpp build_index result."""
        self.game = game
        self.code_index = code_index
        self.disassembler = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64) if capstone else None
        self.address = None
        self.error = None

    def _disassemble(self, address, length=0x200):
        data = self.game.read_bytes(address, length)
        return list(self.disassembler.disasm(data, address)) if data else []

    def find(self):
        """Locate the baseSpeed float. Returns its address or None (self.error says why)."""
        if self.address:
            return self.address
        if self.disassembler is None:
            self.error = 'capstone is not installed (pip install -r requirements.txt)'
            return None
        try:
            index = self.code_index
            if index is None:
                from . import il2cpp
                _, _, index = il2cpp.build_index(extra=())
                self.code_index = index
            settings, base_offset = settings_pointer(self.game, index, self.disassembler)
            if base_offset is None:
                self.error = 'Player.Speed layout not recognised'
                return None
            if not settings:
                self.error = 'PlayerSettings not loaded yet'
                return None
            value = struct.unpack('<f', self.game.read_bytes(settings + base_offset, 4))[0]
            if not 0.0 < value < 100.0:
                self.error = 'sanity check failed: baseSpeed = %r' % value
                return None
            self.address = settings + base_offset
            return self.address
        except Exception as error:
            self.error = str(error)
            return None

    def get(self):
        address = self.find()
        return struct.unpack('<f', self.game.read_bytes(address, 4))[0] if address else None

    def set(self, value):
        address = self.find()
        if address:
            self.game.pm.write_float(address, float(value))
        return address is not None
