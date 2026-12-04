"""Unity Time.timeScale finder and writer (the value behind the game's fast-forward).

Derived from linygany1/korridor-helper, tools/dev/timescale.py (imports adjusted to the package).
Address discovery (no hardcoded addresses):
  GameAssembly: UnityEngine.Time::set_timeScale -> `mov rax, [rip+SLOT]` (resolved icall pointer) -> native fn
  native fn:    `mov rcx, [rip+TM]` (TimeManager global) ; jmp impl
  impl:         `movss dword ptr [rcx + OFF], xmm1`  -> timeScale = *TM + OFF
"""
import re
import struct

try:
    import capstone
except ImportError:
    capstone = None

RIP = re.compile(r'\[rip ([+-]) (0x[0-9a-f]+)\]')


def _rip_target(instruction):
    match = RIP.search(instruction.op_str)
    return instruction.address + instruction.size + int(match.group(2), 16) * (1 if match.group(1) == '+' else -1) if match else None


class TimeScale:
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
        """Locate the timeScale float. Returns its address or None (self.error says why)."""
        if self.address:
            return self.address
        if self.disassembler is None:
            self.error = 'capstone is not installed (pip install -r requirements.txt)'
            return None
        try:
            index = self.code_index
            if index is None:
                from . import il2cpp
                _, _, index = il2cpp.build_index(extra=('UnityEngine.CoreModule.dll',))
            method_va = index['Time']['set_timeScale'][0] + self.game.delta
            slot_address = next((_rip_target(instruction) for instruction in self._disassemble(method_va, 64)
                                 if instruction.mnemonic == 'mov' and instruction.op_str.startswith('rax, qword ptr [rip')), None)
            native_fn = self.game.read_u64(slot_address) if slot_address else 0
            if not native_fn:
                self.error = 'icall not resolved yet (pause and unpause the game once, then it is found)'
                return None
            instructions = self._disassemble(native_fn, 32)
            time_manager_global = _rip_target(instructions[0]) if instructions and instructions[0].mnemonic == 'mov' else None
            implementation = next((int(instruction.op_str, 16) for instruction in instructions
                                   if instruction.mnemonic == 'jmp' and instruction.op_str.startswith('0x')), None)
            time_manager = self.game.read_u64(time_manager_global) if time_manager_global else 0
            field_offset = None
            visited, pending = set(), [implementation or native_fn]
            while pending and field_offset is None:
                address = pending.pop()
                if address in visited:
                    continue
                visited.add(address)
                for instruction in self._disassemble(address, 512):
                    match = re.match(r'dword ptr \[rcx \+ (0x[0-9a-f]+)\], xmm1', instruction.op_str)
                    if instruction.mnemonic == 'movss' and match:
                        field_offset = int(match.group(1), 16)
                        break
                    if instruction.mnemonic.startswith('j') and instruction.op_str.startswith('0x'):
                        pending.append(int(instruction.op_str, 16))
                    if instruction.mnemonic == 'ret':
                        break
            if not time_manager or field_offset is None:
                self.error = 'TimeManager (%s) or field (%s) not found' % (hex(time_manager or 0), field_offset)
                return None
            value = struct.unpack('<f', self.game.read_bytes(time_manager + field_offset, 4))[0]
            if not 0.0 <= value <= 100.0:
                self.error = 'sanity check failed: timeScale = %r' % value
                return None
            self.address = time_manager + field_offset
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
