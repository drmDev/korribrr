"""Low health warning window: big outlined text over a soft red glow, drawn with per-pixel alpha.

The overlay panel uses a color key, which cannot blend a soft glow with the game. This window
is a separate click-through, no-activate popup updated with UpdateLayeredWindow, so every pixel
has its own alpha. The bitmap is rendered once per game window height with Pillow and cached;
pulse and fade only change the constant alpha of the blit, so each frame is cheap.

It must be created, shown and destroyed on the thread that pumps messages (the overlay thread).

Run the self-test (shows the warning for a few seconds):
    python -m korribrr.alert_window
"""
import ctypes
import ctypes.wintypes as wt
import os

_user32 = ctypes.WinDLL('user32')
_gdi32 = ctypes.WinDLL('gdi32')
_kernel32 = ctypes.WinDLL('kernel32')

WS_POPUP = 0x80000000
WS_EX_TOPMOST, WS_EX_TRANSPARENT, WS_EX_TOOLWINDOW = 0x8, 0x20, 0x80
WS_EX_LAYERED, WS_EX_NOACTIVATE = 0x80000, 0x08000000
SW_HIDE = 0
HWND_TOPMOST = -1
SWP_NOSIZE, SWP_NOMOVE, SWP_NOACTIVATE, SWP_SHOWWINDOW = 0x1, 0x2, 0x10, 0x40
ULW_ALPHA = 2
AC_SRC_OVER, AC_SRC_ALPHA = 0, 1

PRIMARY_TEXT = 'MOVE!'
SECONDARY_TEXT = 'LOW HEALTH'
PRIMARY_COLOR = (255, 64, 40, 255)
SECONDARY_COLOR = (255, 132, 64, 255)
OUTLINE_COLOR = (20, 4, 4, 255)
GLOW_COLOR = '#D01414'
GLOW_STRENGTH = 0.75
TOP_FRACTION = 0.07            # top of the text, as a fraction of the game window height
PRIMARY_FRACTION = 0.075       # text sizes, as a fraction of the game window height
SECONDARY_FRACTION = 0.030


class BLENDFUNCTION(ctypes.Structure):
    _fields_ = [('BlendOp', ctypes.c_ubyte), ('BlendFlags', ctypes.c_ubyte),
                ('SourceConstantAlpha', ctypes.c_ubyte), ('AlphaFormat', ctypes.c_ubyte)]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [('biSize', wt.DWORD), ('biWidth', wt.LONG), ('biHeight', wt.LONG),
                ('biPlanes', wt.WORD), ('biBitCount', wt.WORD), ('biCompression', wt.DWORD),
                ('biSizeImage', wt.DWORD), ('biXPelsPerMeter', wt.LONG), ('biYPelsPerMeter', wt.LONG),
                ('biClrUsed', wt.DWORD), ('biClrImportant', wt.DWORD)]


def _bind():
    _user32.CreateWindowExW.restype = wt.HWND
    _user32.CreateWindowExW.argtypes = [wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD, ctypes.c_int,
                                        ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.HWND, wt.HMENU,
                                        wt.HINSTANCE, wt.LPVOID]
    _user32.DestroyWindow.argtypes = [wt.HWND]
    _user32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
    _user32.SetWindowPos.argtypes = [wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                     ctypes.c_int, wt.UINT]
    _user32.UpdateLayeredWindow.argtypes = [wt.HWND, wt.HDC, ctypes.POINTER(wt.POINT),
                                            ctypes.POINTER(wt.SIZE), wt.HDC, ctypes.POINTER(wt.POINT),
                                            wt.DWORD, ctypes.POINTER(BLENDFUNCTION), wt.DWORD]
    _user32.UpdateLayeredWindow.restype = wt.BOOL
    _gdi32.CreateCompatibleDC.restype = wt.HDC
    _gdi32.CreateCompatibleDC.argtypes = [wt.HDC]
    _gdi32.CreateDIBSection.restype = wt.HBITMAP
    _gdi32.CreateDIBSection.argtypes = [wt.HDC, ctypes.c_void_p, wt.UINT, ctypes.c_void_p,
                                        wt.HANDLE, wt.DWORD]
    _gdi32.SelectObject.restype = wt.HGDIOBJ
    _gdi32.SelectObject.argtypes = [wt.HDC, wt.HGDIOBJ]
    _gdi32.DeleteObject.argtypes = [wt.HGDIOBJ]
    _gdi32.DeleteDC.argtypes = [wt.HDC]
    _kernel32.GetModuleHandleW.restype = wt.HMODULE
    _kernel32.GetModuleHandleW.argtypes = [wt.LPCWSTR]


_bind()


def _tint(image, color):
    """Recolor a white RGBA image to `color` ('#rrggbb'), keeping its alpha."""
    from PIL import Image
    r, g, b = int(color[1:3], 16), int(color[3:5], 16), int(color[5:7], 16)
    tinted = Image.new('RGBA', image.size, (r, g, b, 0))
    tinted.putalpha(image.getchannel('A'))
    return tinted


def alert_position(client, width, height, margin_y):
    """Top-left of the warning window: horizontally centered, text top near the top of the client."""
    x, y, client_w, client_h = client
    left = x + (client_w - width) // 2
    top = y + max(0, int(client_h * TOP_FRACTION) - margin_y)
    return left, top


class AlertWindow:
    def __init__(self, font_path, glow_path):
        self._font_path = font_path
        self._glow_path = glow_path
        self._hwnd = None
        self._memdc = None
        self._bitmap = None
        self._key = None
        self._size = (0, 0)
        self._margin_y = 0
        self._visible = False
        self.failed = False

    # ------------------------------------------------------------------ lifecycle
    def create(self):
        """Create the hidden popup. Returns False (and marks the window failed) on any error."""
        try:
            ex = (WS_EX_TOPMOST | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_LAYERED | WS_EX_NOACTIVATE)
            self._hwnd = _user32.CreateWindowExW(ex, 'Static', None, WS_POPUP, 0, 0, 1, 1, None, None,
                                                 _kernel32.GetModuleHandleW(None), None)
            if not self._hwnd:
                raise OSError('CreateWindowExW failed')
            return True
        except Exception as error:
            print('alert window disabled: %s' % error, flush=True)
            self.failed = True
            return False

    def destroy(self):
        self._free_bitmap()
        if self._hwnd:
            try:
                _user32.DestroyWindow(self._hwnd)
            except Exception:
                pass
        self._hwnd = None
        self._visible = False

    def _free_bitmap(self):
        if self._bitmap:
            _gdi32.DeleteObject(self._bitmap)
        if self._memdc:
            _gdi32.DeleteDC(self._memdc)
        self._bitmap = None
        self._memdc = None
        self._key = None

    # ------------------------------------------------------------------ rendering
    def _render(self, client_h):
        """Render the warning for a game window height. Returns (width, height, margin_y, BGRA bytes)."""
        from PIL import Image, ImageDraw, ImageFont
        big = max(24, int(client_h * PRIMARY_FRACTION))
        small = max(12, int(client_h * SECONDARY_FRACTION))
        font_big = ImageFont.truetype(self._font_path, big)
        font_small = ImageFont.truetype(self._font_path, small)
        stroke_big = max(2, big // 14)
        stroke_small = max(1, small // 12)
        probe = ImageDraw.Draw(Image.new('RGBA', (1, 1)))
        box_big = probe.textbbox((0, 0), PRIMARY_TEXT, font=font_big, stroke_width=stroke_big)
        box_small = probe.textbbox((0, 0), SECONDARY_TEXT, font=font_small, stroke_width=stroke_small)
        w_big, h_big = box_big[2] - box_big[0], box_big[3] - box_big[1]
        w_small, h_small = box_small[2] - box_small[0], box_small[3] - box_small[1]
        gap = max(2, small // 2)
        text_w = max(w_big, w_small)
        text_h = h_big + gap + h_small
        margin_x = int(text_w * 0.55)
        margin_y = int(text_h * 0.75)
        width, height = text_w + margin_x * 2, text_h + margin_y * 2
        image = Image.new('RGBA', (width, height), (0, 0, 0, 0))

        if os.path.isfile(self._glow_path):
            with Image.open(self._glow_path) as source:
                glow = _tint(source.convert('RGBA'), GLOW_COLOR).resize((width, height), Image.LANCZOS)
            alpha = glow.getchannel('A').point(lambda v: int(v * GLOW_STRENGTH))
            glow.putalpha(alpha)
            image.alpha_composite(glow)

        draw = ImageDraw.Draw(image)
        cx = width // 2
        draw.text((cx - w_big // 2 - box_big[0], margin_y - box_big[1]), PRIMARY_TEXT, font=font_big,
                  fill=PRIMARY_COLOR, stroke_width=stroke_big, stroke_fill=OUTLINE_COLOR)
        draw.text((cx - w_small // 2 - box_small[0], margin_y + h_big + gap - box_small[1]), SECONDARY_TEXT,
                  font=font_small, fill=SECONDARY_COLOR, stroke_width=stroke_small, stroke_fill=OUTLINE_COLOR)

        r, g, b, a = image.convert('RGBa').split()          # premultiplied, as UpdateLayeredWindow expects
        data = Image.merge('RGBA', (b, g, r, a)).tobytes()  # BGRA byte order
        return width, height, margin_y, data

    def _upload(self, width, height, data):
        self._free_bitmap()
        memdc = _gdi32.CreateCompatibleDC(None)
        header = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), width, -height, 1, 32, 0, 0, 0, 0, 0, 0)
        bits = ctypes.c_void_p()
        bitmap = _gdi32.CreateDIBSection(memdc, ctypes.byref(header), 0, ctypes.byref(bits), None, 0)
        if not bitmap or not bits:
            _gdi32.DeleteDC(memdc)
            raise OSError('CreateDIBSection failed')
        ctypes.memmove(bits, data, len(data))
        _gdi32.SelectObject(memdc, bitmap)
        self._memdc, self._bitmap = memdc, bitmap

    # ------------------------------------------------------------------ display
    def show(self, client, alpha):
        """Draw the warning for a game window rect (x, y, w, h) at `alpha` (0..1). Returns True on success."""
        if self.failed or not self._hwnd:
            return False
        try:
            client_h = client[3]
            if self._key != client_h:
                width, height, self._margin_y, data = self._render(client_h)
                self._upload(width, height, data)
                self._size = (width, height)
                self._key = client_h
            width, height = self._size
            left, top = alert_position(client, width, height, self._margin_y)
            point = wt.POINT(left, top)
            size = wt.SIZE(width, height)
            source = wt.POINT(0, 0)
            blend = BLENDFUNCTION(AC_SRC_OVER, 0, max(0, min(255, int(255 * alpha))), AC_SRC_ALPHA)
            ok = _user32.UpdateLayeredWindow(self._hwnd, None, ctypes.byref(point), ctypes.byref(size),
                                             self._memdc, ctypes.byref(source), 0, ctypes.byref(blend), ULW_ALPHA)
            if not ok:
                raise OSError('UpdateLayeredWindow failed (%d)' % ctypes.get_last_error())
            if not self._visible:
                _user32.SetWindowPos(self._hwnd, HWND_TOPMOST, 0, 0, 0, 0,
                                     SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_SHOWWINDOW)
                self._visible = True
            return True
        except Exception as error:
            print('alert window disabled: %s' % error, flush=True)
            self.failed = True
            self.hide()
            return False

    def hide(self):
        if self._visible and self._hwnd:
            _user32.ShowWindow(self._hwnd, SW_HIDE)
        self._visible = False


def _pump():
    msg = wt.MSG()
    while _user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
        _user32.TranslateMessage(ctypes.byref(msg))
        _user32.DispatchMessageW(ctypes.byref(msg))


def _self_test(seconds=4.0):
    import time
    from korribrr.alert import alert_alpha
    from korribrr.overlay import FONT_PATH, GLOW_PATH, _set_dpi_awareness, game_rect
    _set_dpi_awareness()
    window = AlertWindow(FONT_PATH, GLOW_PATH)
    if not window.create():
        return
    client = game_rect() or (0, 0, _user32.GetSystemMetrics(0), _user32.GetSystemMetrics(1))
    print('alert self-test: showing for %.0f seconds over %r' % (seconds, client), flush=True)
    duration = 2.0
    start = time.monotonic()
    shown = 0
    while time.monotonic() - start < seconds:
        elapsed = time.monotonic() - start
        if elapsed < duration and window.show(client, alert_alpha(elapsed, duration)):
            shown += 1
        elif elapsed >= duration:
            window.hide()
        _pump()
        time.sleep(0.03)
    window.destroy()
    print('alert self-test: done (%d frames drawn, failed=%s)' % (shown, window.failed), flush=True)


if __name__ == '__main__':
    _self_test()
