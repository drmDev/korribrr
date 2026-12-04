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


def _rip_target(ins):
    m = RIP.search(ins.op_str)
    return ins.address + ins.size + int(m.group(2), 16) * (1 if m.group(1) == '+' else -1) if m else None


class TimeScale:
    def __init__(self, game, code_index=None):
        """game: memory reader with .bytes(), .q(), .pm, .delta. code_index: optional il2cpp build_index result."""
        self.g = game
        self.code_index = code_index
        self.cs = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64) if capstone else None
        self.addr = None
        self.err = None

    def _dis(self, a, n=0x200):
        b = self.g.bytes(a, n)
        return list(self.cs.disasm(b, a)) if b else []

    def find(self):
        """Locate the timeScale float. Returns its address or None (self.err says why)."""
        if self.addr:
            return self.addr
        if self.cs is None:
            self.err = 'capstone is not installed (pip install -r requirements.txt)'
            return None
        try:
            idx = self.code_index
            if idx is None:
                from . import il2cpp
                _, _, idx = il2cpp.build_index(extra=('UnityEngine.CoreModule.dll',))
            va = idx['Time']['set_timeScale'][0] + self.g.delta
            slot = next((_rip_target(i) for i in self._dis(va, 64)
                         if i.mnemonic == 'mov' and i.op_str.startswith('rax, qword ptr [rip')), None)
            fn = self.g.q(slot) if slot else 0
            if not fn:
                self.err = 'icall not resolved yet (pause and unpause the game once, then it is found)'
                return None
            ins = self._dis(fn, 32)
            tm_global = _rip_target(ins[0]) if ins and ins[0].mnemonic == 'mov' else None
            impl = next((int(i.op_str, 16) for i in ins if i.mnemonic == 'jmp' and i.op_str.startswith('0x')), None)
            tm = self.g.q(tm_global) if tm_global else 0
            off = None
            seen, todo = set(), [impl or fn]
            while todo and off is None:
                a = todo.pop()
                if a in seen:
                    continue
                seen.add(a)
                for i in self._dis(a, 512):
                    m = re.match(r'dword ptr \[rcx \+ (0x[0-9a-f]+)\], xmm1', i.op_str)
                    if i.mnemonic == 'movss' and m:
                        off = int(m.group(1), 16)
                        break
                    if i.mnemonic.startswith('j') and i.op_str.startswith('0x'):
                        todo.append(int(i.op_str, 16))
                    if i.mnemonic == 'ret':
                        break
            if not tm or off is None:
                self.err = 'TimeManager (%s) or field (%s) not found' % (hex(tm or 0), off)
                return None
            v = struct.unpack('<f', self.g.bytes(tm + off, 4))[0]
            if not 0.0 <= v <= 100.0:
                self.err = 'sanity check failed: timeScale = %r' % v
                return None
            self.addr = tm + off
            return self.addr
        except Exception as ex:
            self.err = str(ex)
            return None

    def get(self):
        a = self.find()
        return struct.unpack('<f', self.g.bytes(a, 4))[0] if a else None

    def set(self, value):
        a = self.find()
        if a:
            self.g.pm.write_float(a, float(value))
        return a is not None
