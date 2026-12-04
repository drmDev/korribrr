"""Unit tests for game folder detection."""
import os
import tempfile
import unittest
from unittest import mock

from korribrr import gamepath


def make_install(folder):
    open(os.path.join(folder, 'GameAssembly.dll'), 'w').close()
    os.mkdir(os.path.join(folder, 'KORRIDOR_Data'))


class OkTests(unittest.TestCase):
    def test_ok_true(self):
        with tempfile.TemporaryDirectory() as folder:
            make_install(folder)
            self.assertTrue(gamepath._ok(folder))

    def test_ok_false_missing(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertFalse(gamepath._ok(folder))

    def test_ok_false_empty(self):
        self.assertFalse(gamepath._ok(''))


class FindTests(unittest.TestCase):
    def test_find_uses_process(self):
        with tempfile.TemporaryDirectory() as folder:
            make_install(folder)
            with mock.patch.object(gamepath, '_from_process', return_value=folder), \
                    mock.patch.object(gamepath, '_steam_libraries', return_value=[]):
                self.assertEqual(gamepath.find(), folder)

    def test_find_none(self):
        with mock.patch.object(gamepath, '_from_process', return_value=None), \
                mock.patch.object(gamepath, '_steam_libraries', return_value=[]):
            self.assertIsNone(gamepath.find())


if __name__ == '__main__':
    unittest.main()
