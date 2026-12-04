"""Unit tests for the time-scale finder helpers and get/set."""
import struct
import unittest
from unittest import mock

from korribrr import timescale


class FakeInstruction:
    def __init__(self, op_str, address=0x1000, size=7):
        self.op_str = op_str
        self.address = address
        self.size = size


class RipTargetTests(unittest.TestCase):
    def test_positive(self):
        ins = FakeInstruction('[rip + 0x10]', address=0x1000, size=7)
        self.assertEqual(timescale._rip_target(ins), 0x1000 + 7 + 0x10)

    def test_negative(self):
        ins = FakeInstruction('[rip - 0x10]', address=0x1000, size=7)
        self.assertEqual(timescale._rip_target(ins), 0x1000 + 7 - 0x10)

    def test_no_match(self):
        self.assertIsNone(timescale._rip_target(FakeInstruction('rax, rbx')))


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


class TimeScaleTests(unittest.TestCase):
    def test_find_without_capstone(self):
        with mock.patch.object(timescale, 'capstone', None):
            ts = timescale.TimeScale(FakeGame())
        self.assertIsNone(ts.find())
        self.assertIn('capstone', ts.error)

    def test_get_and_set(self):
        game = FakeGame({(0x2000, 4): struct.pack('<f', 2.0)})
        ts = timescale.TimeScale.__new__(timescale.TimeScale)
        ts.game = game
        ts.address = 0x2000
        self.assertAlmostEqual(ts.get(), 2.0)
        self.assertTrue(ts.set(3.0))
        self.assertEqual(game.pm.writes, [(0x2000, 3.0)])

    def test_set_without_address(self):
        game = FakeGame()
        ts = timescale.TimeScale.__new__(timescale.TimeScale)
        ts.game = game
        ts.address = None
        ts.error = None
        ts.disassembler = None
        self.assertFalse(ts.set(2.0))
        self.assertEqual(game.pm.writes, [])


if __name__ == '__main__':
    unittest.main()
