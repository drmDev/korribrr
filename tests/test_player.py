"""Unit tests for the player base-speed finder helpers and get/set."""
import struct
import unittest
from unittest import mock

from korribrr import player


class FakeInstruction:
    def __init__(self, mnemonic, op_str, address=0x1000, size=7):
        self.mnemonic = mnemonic
        self.op_str = op_str
        self.address = address
        self.size = size


class ParseLayoutTests(unittest.TestCase):
    def test_parses_offsets(self):
        instructions = [
            FakeInstruction('mov', 'rax, qword ptr [rip + 0x100]', 0x1000, 7),
            FakeInstruction('mov', 'rax, qword ptr [rax + 0xb8]', 0x1007, 4),
            FakeInstruction('mov', 'rcx, qword ptr [rax + 0x28]', 0x100b, 4),
            FakeInstruction('movss', 'xmm7, dword ptr [rcx + 0x18]', 0x100f, 5),
        ]
        class_slot, static_offset, base_offset = player._parse_layout(instructions)
        self.assertEqual(class_slot, 0x1000 + 7 + 0x100)
        self.assertEqual(static_offset, 0x28)
        self.assertEqual(base_offset, 0x18)

    def test_missing_layout(self):
        self.assertEqual(player._parse_layout([]), (None, None, None))


class FakePm:
    def __init__(self):
        self.writes = []

    def write_float(self, address, value):
        self.writes.append((address, value))


class FakeGame:
    def __init__(self, data=None):
        self.data = data or {}
        self.pm = FakePm()

    def read_bytes(self, address, length):
        return self.data.get((address, length))


class PlayerSpeedTests(unittest.TestCase):
    def test_find_without_capstone(self):
        with mock.patch.object(player, 'capstone', None):
            speed = player.PlayerSpeed(FakeGame())
        self.assertIsNone(speed.find())
        self.assertIn('capstone', speed.error)

    def test_get_and_set(self):
        game = FakeGame({(0x2000, 4): struct.pack('<f', 4.0)})
        speed = player.PlayerSpeed.__new__(player.PlayerSpeed)
        speed.game = game
        speed.address = 0x2000
        self.assertAlmostEqual(speed.get(), 4.0)
        self.assertTrue(speed.set(6.0))
        self.assertEqual(game.pm.writes, [(0x2000, 6.0)])

    def test_set_without_address(self):
        game = FakeGame()
        speed = player.PlayerSpeed.__new__(player.PlayerSpeed)
        speed.game = game
        speed.address = None
        speed.error = None
        speed.disassembler = None
        self.assertFalse(speed.set(6.0))
        self.assertEqual(game.pm.writes, [])


if __name__ == '__main__':
    unittest.main()
