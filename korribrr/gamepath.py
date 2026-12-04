"""Find the KORRIDOR install folder (the one with GameAssembly.dll and KORRIDOR_Data).

Derived from linygany1/korridor-helper, tools/gamepath.py (trimmed: no config override file).
Order: running KORRIDOR.exe -> Steam libraries -> common default drive paths. Read-only.
"""
import ctypes
import os
import re


def _ok(folder):
    return bool(folder) and os.path.isfile(os.path.join(folder, 'GameAssembly.dll')) and \
        os.path.isdir(os.path.join(folder, 'KORRIDOR_Data'))


def _from_process():
    """Image path of a running KORRIDOR.exe (QueryFullProcessImageNameW, limited query rights)."""
    try:
        import pymem.process
        for process in pymem.process.list_processes():
            if process.szExeFile.decode(errors='ignore').lower() == 'korridor.exe':
                kernel32 = ctypes.windll.kernel32
                handle = kernel32.OpenProcess(0x1000, False, process.th32ProcessID)   # PROCESS_QUERY_LIMITED_INFORMATION
                if not handle:
                    continue
                try:
                    buffer = ctypes.create_unicode_buffer(1024)
                    size = ctypes.c_ulong(1024)
                    if kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
                        return os.path.dirname(buffer.value)
                finally:
                    kernel32.CloseHandle(handle)
    except Exception:
        pass
    return None


def _steam_libraries():
    roots = []
    try:
        import winreg
        for hive, key, value in ((winreg.HKEY_CURRENT_USER, r'Software\Valve\Steam', 'SteamPath'),
                                 (winreg.HKEY_LOCAL_MACHINE, r'SOFTWARE\WOW6432Node\Valve\Steam', 'InstallPath'),
                                 (winreg.HKEY_LOCAL_MACHINE, r'SOFTWARE\Valve\Steam', 'InstallPath')):
            try:
                with winreg.OpenKey(hive, key) as key_handle:
                    roots.append(winreg.QueryValueEx(key_handle, value)[0])
            except OSError:
                pass
    except Exception:
        pass
    roots += [r'C:\Program Files (x86)\Steam', r'C:\Program Files\Steam']
    libraries = []
    for root in roots:
        root = os.path.normpath(root)
        if root not in libraries:
            libraries.append(root)
        vdf_path = os.path.join(root, 'steamapps', 'libraryfolders.vdf')
        try:
            with open(vdf_path, encoding='utf-8', errors='ignore') as file:
                for match in re.finditer(r'"path"\s+"([^"]+)"', file.read()):
                    path = os.path.normpath(match.group(1).replace('\\\\', '\\'))
                    if path not in libraries:
                        libraries.append(path)
        except OSError:
            pass
    for drive in 'CDEFGH':
        path = drive + r':\SteamLibrary'
        if path not in libraries:
            libraries.append(path)
    return libraries


def find():
    """Return the game folder or None."""
    candidates = [_from_process()]
    for library in _steam_libraries():
        base_path = os.path.join(library, 'steamapps', 'common', 'KORRIDOR')
        candidates += [os.path.join(base_path, 'KORRIDOR'), base_path]
    for candidate in candidates:
        if candidate and _ok(candidate):
            return candidate
    return None
