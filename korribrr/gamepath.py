"""Find the KORRIDOR install folder (the one with GameAssembly.dll and KORRIDOR_Data).

Derived from linygany1/korridor-helper, tools/gamepath.py (trimmed: no config override file).
Order: running KORRIDOR.exe -> Steam libraries -> common default drive paths. Read-only.
"""
import ctypes
import os
import re


def _ok(d):
    return bool(d) and os.path.isfile(os.path.join(d, 'GameAssembly.dll')) and \
        os.path.isdir(os.path.join(d, 'KORRIDOR_Data'))


def _from_process():
    """Image path of a running KORRIDOR.exe (QueryFullProcessImageNameW, limited query rights)."""
    try:
        import pymem.process
        for p in pymem.process.list_processes():
            if p.szExeFile.decode(errors='ignore').lower() == 'korridor.exe':
                k32 = ctypes.windll.kernel32
                h = k32.OpenProcess(0x1000, False, p.th32ProcessID)   # PROCESS_QUERY_LIMITED_INFORMATION
                if not h:
                    continue
                try:
                    buf = ctypes.create_unicode_buffer(1024)
                    n = ctypes.c_ulong(1024)
                    if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)):
                        return os.path.dirname(buf.value)
                finally:
                    k32.CloseHandle(h)
    except Exception:
        pass
    return None


def _steam_libraries():
    roots = []
    try:
        import winreg
        for hive, key, val in ((winreg.HKEY_CURRENT_USER, r'Software\Valve\Steam', 'SteamPath'),
                               (winreg.HKEY_LOCAL_MACHINE, r'SOFTWARE\WOW6432Node\Valve\Steam', 'InstallPath'),
                               (winreg.HKEY_LOCAL_MACHINE, r'SOFTWARE\Valve\Steam', 'InstallPath')):
            try:
                with winreg.OpenKey(hive, key) as k:
                    roots.append(winreg.QueryValueEx(k, val)[0])
            except OSError:
                pass
    except Exception:
        pass
    roots += [r'C:\Program Files (x86)\Steam', r'C:\Program Files\Steam']
    libs = []
    for r in roots:
        r = os.path.normpath(r)
        if r not in libs:
            libs.append(r)
        vdf = os.path.join(r, 'steamapps', 'libraryfolders.vdf')
        try:
            for m in re.finditer(r'"path"\s+"([^"]+)"', open(vdf, encoding='utf-8', errors='ignore').read()):
                p = os.path.normpath(m.group(1).replace('\\\\', '\\'))
                if p not in libs:
                    libs.append(p)
        except OSError:
            pass
    for drive in 'CDEFGH':
        p = drive + r':\SteamLibrary'
        if p not in libs:
            libs.append(p)
    return libs


def find():
    """Return the game folder or None."""
    cands = [_from_process()]
    for lib in _steam_libraries():
        base = os.path.join(lib, 'steamapps', 'common', 'KORRIDOR')
        cands += [os.path.join(base, 'KORRIDOR'), base]
    for c in cands:
        if c and _ok(c):
            return c
    return None
