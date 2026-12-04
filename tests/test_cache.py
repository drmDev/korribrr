"""Unit tests for the class-slot cache load/ensure flow."""
import os
import tempfile
import unittest
from unittest import mock

from korribrr import cache


class CacheTests(unittest.TestCase):
    def test_build_missing_metadata(self):
        with tempfile.TemporaryDirectory() as folder:
            open(os.path.join(folder, 'GameAssembly.dll'), 'w').close()
            os.mkdir(os.path.join(folder, 'KORRIDOR_Data'))
            with self.assertRaises(RuntimeError):
                cache.build(game_dir=folder)

    def test_load_missing_returns_none(self):
        with tempfile.TemporaryDirectory() as folder:
            with mock.patch.object(cache, 'CACHE', os.path.join(folder, 'missing.json')), \
                    mock.patch.object(cache.gamepath, 'find', return_value=folder):
                self.assertIsNone(cache.load())

    def test_ensure_builds_and_loads(self):
        with tempfile.TemporaryDirectory() as folder:
            dll = os.path.join(folder, 'GameAssembly.dll')
            open(dll, 'w').close()
            cache_path = os.path.join(folder, 'klass_slots.json')
            built = dict(dll_size=os.path.getsize(dll), image_base=0x1000, slots=[1, 2], fields={})
            with mock.patch.object(cache, 'CACHE', cache_path), \
                    mock.patch.object(cache, 'CACHE_DIR', folder), \
                    mock.patch.object(cache.gamepath, 'find', return_value=folder), \
                    mock.patch.object(cache, 'build', return_value=built):
                self.assertEqual(cache.ensure(), built)
                self.assertTrue(os.path.exists(cache_path))
                self.assertEqual(cache.load(), built)


if __name__ == '__main__':
    unittest.main()
