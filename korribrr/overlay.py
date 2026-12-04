"""Minimal KORRIBRR overlay: a small, click-through, translucent panel over the game window.

Render-only. It knows nothing about game memory or the gameplay loop; the caller hands it an
immutable OverlayState and it draws that. Tk lives on its own daemon thread, so the gameplay
loop never blocks on window work.

The look is an infernal dungeon plaque: blackened stone, iron framing, ember glow, bone text
and a large gold speed value. Everything is drawn with Tk canvas primitives, so there are no
image assets or extra dependencies.

Run the self-test (shows a sample panel for a few seconds):
    python -m korribrr.overlay
"""
import ctypes
import ctypes.wintypes as wt
import os
import threading
from dataclasses import dataclass

user32 = ctypes.windll.user32

GWL_EXSTYLE = -20
WS_EX_LAYERED, WS_EX_TRANSPARENT, WS_EX_TOOLWINDOW, WS_EX_NOACTIVATE = 0x80000, 0x20, 0x80, 0x08000000

KEY = '#010101'            # transparent color key (corners and gaps)
STONE = '#0d0c0b'
STONE_GRAIN = '#1a1714'
IRON = '#2a2622'
IRON_LIGHT = '#4a443c'
IRON_HIGHLIGHT = '#6a6258'
EMBER_GLOW = '#3a1a10'
EMBER = '#6a2414'
EMBER_BRIGHT = '#c0502a'
GOLD = '#e8a33a'
BONE = '#d8cfc0'
BONE_DIM = '#b8ad9c'
SHADOW = '#1a0e08'
PANEL_ALPHA = 0.85
REFERENCE_HEIGHT = 1017.0
MIN_SCALE, MAX_SCALE = 0.6, 2.0
TICK_MS = 33
FONT = 'Metal Mania'
FONT_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                         'assets', 'fonts', 'MetalMania-Regular.ttf')
FRAME_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                          'assets', 'pngs', 'ui_frame.png')
# Font sizes in pixels at the reference height; scaled with the game window.
FONT_SIZES = dict(title=14, speed=42, label=11, hint=11, body=14, heading=12, gem=14)
FONT_MIN = dict(title=9, speed=24, label=7, hint=7, body=9, heading=8, gem=9)
VK_V = 0x56

GEM_ORDER = ('gem_damage', 'gem_rate_of_fire', 'gem_armor', 'gem_regen', 'gem_holy')
GEM_LABELS = {'gem_damage': 'Damage', 'gem_rate_of_fire': 'Rate of Fire', 'gem_armor': 'Armor',
              'gem_regen': 'Regen', 'gem_holy': 'Holy'}
GEM_COLORS = {'gem_damage': '#d84a2a', 'gem_rate_of_fire': '#e06a30', 'gem_armor': '#6a8aa8',
              'gem_regen': '#6a9a5a', 'gem_holy': '#d8c070'}


@dataclass(frozen=True)
class OverlayState:
    """Everything the overlay draws. Built by the gameplay loop, read by the overlay thread."""
    active: bool = False
    speed: float = 1.0
    auto_slow: bool = False
    movement: float = 1.0
    stage: int = 1
    gems: tuple = ()       # ((gem_id, multiplier), ...)


INACTIVE = OverlayState()


def format_multiplier(value):
    return '%.2fx' % value


def _scale_for(height):
    return max(MIN_SCALE, min(MAX_SCALE, height / REFERENCE_HEIGHT))


def _panel_geometry(client_w, client_h, panel_w, panel_h, left=0.15, top=0.40):
    """Top-left of the panel as fractions of the client area."""
    return int(client_w * left), int(client_h * top)


def _panel_width(content_w, inner, client_w):
    """Panel width: content plus padding, capped at 25% of the client width."""
    return min(content_w + inner * 2, int(client_w * 0.25))


def _set_dpi_awareness():
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)      # per-monitor
    except Exception:
        try:
            user32.SetProcessDPIAware()
        except Exception:
            pass


def _load_font():
    """Make the bundled font available to this process (no system install needed)."""
    if not os.path.isfile(FONT_PATH):
        return False
    try:
        return bool(ctypes.windll.gdi32.AddFontResourceExW(FONT_PATH, 0x10, 0))  # FR_PRIVATE
    except Exception:
        return False


def _frame_size():
    """(width, height) of the bundled frame image, or None if Pillow or the file is missing."""
    try:
        from PIL import Image
    except ImportError:
        return None
    if not os.path.isfile(FRAME_PATH):
        return None
    try:
        with Image.open(FRAME_PATH) as image:
            return image.size
    except Exception:
        return None


def game_rect(title='KORRIDOR'):
    """Client area of the game window in screen pixels: (x, y, w, h) or None."""
    hwnd = user32.FindWindowW(None, title)
    if not hwnd or user32.IsIconic(hwnd):
        return None
    r = wt.RECT()
    user32.GetClientRect(hwnd, ctypes.byref(r))
    pt = wt.POINT(0, 0)
    user32.ClientToScreen(hwnd, ctypes.byref(pt))
    return pt.x, pt.y, r.right - r.left, r.bottom - r.top


def game_is_foreground(title='KORRIDOR'):
    return user32.GetForegroundWindow() == user32.FindWindowW(None, title)


class NullOverlay:
    """Stand-in when the overlay is disabled: the gameplay loop never branches."""

    def start(self):
        pass

    def publish(self, state):
        pass

    def stop(self):
        pass


class Overlay:
    def __init__(self, left=0.15, top=0.40, require_game=True, require_focus=True):
        self._left = left
        self._top = top
        self._require_game = require_game
        self._require_focus = require_focus
        self._lock = threading.Lock()
        self._latest = INACTIVE
        self._stop = threading.Event()
        self._thread = None
        self._root = None
        self._win = None
        self._canvas = None
        self._hwnd = None
        self._items = None
        self._client = None
        self._visible = False
        self._v_down = False
        self._enabled = True
        self._frame_image = None
        self._error = None

    # ------------------------------------------------------------------ public
    def start(self):
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def publish(self, state):
        with self._lock:
            self._latest = state

    def stop(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=1.5)

    # ------------------------------------------------------------------ thread
    def _run(self):
        try:
            _set_dpi_awareness()
            _load_font()
            import tkinter as tk
            tk.NoDefaultRoot()
            self._tk = tk
            self._root = tk.Tk()
            self._root.withdraw()
            self._win = tk.Toplevel(self._root)
            self._win.overrideredirect(True)
            self._win.attributes('-topmost', True)
            self._win.configure(bg=KEY)
            self._win.attributes('-transparentcolor', KEY)
            self._win.attributes('-alpha', PANEL_ALPHA)
            self._canvas = tk.Canvas(self._win, bg=KEY, highlightthickness=0, bd=0)
            self._canvas.pack(fill='both', expand=True)
            self._win.update_idletasks()
            self._hwnd = user32.GetParent(self._win.winfo_id())
            ex = user32.GetWindowLongW(self._hwnd, GWL_EXSTYLE)
            user32.SetWindowLongW(self._hwnd, GWL_EXSTYLE, ex | WS_EX_LAYERED | WS_EX_TRANSPARENT
                                  | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE)
            self._win.withdraw()
            self._root.after(0, self._tick)
            self._root.mainloop()
        except Exception as error:
            self._error = error
            print('overlay disabled: %s' % error, flush=True)
        finally:
            root, self._root = self._root, None
            self._win = None
            self._canvas = None
            self._items = None
            self._frame_image = None
            self._tk = None
            if root is not None:
                try:
                    root.destroy()
                except Exception:
                    pass

    def _tick(self):
        if self._stop.is_set():
            try:
                self._root.destroy()
            except Exception:
                pass
            return
        try:
            self._step()
        except Exception as error:
            if str(error) != str(self._error):
                self._error = error
                print('overlay error: %s' % error)
        self._root.after(TICK_MS, self._tick)

    def _poll_toggle(self):
        down = bool(user32.GetAsyncKeyState(VK_V) & 0x8000)
        if down and not self._v_down:
            self._enabled = not self._enabled
        self._v_down = down

    def _step(self):
        self._poll_toggle()
        with self._lock:
            state = self._latest
        if not self._enabled:
            self._hide()
            return
        rect = game_rect()
        if rect is None and not self._require_game:
            rect = (0, 0, self._root.winfo_screenwidth(), self._root.winfo_screenheight())
        if not rect or not state.active or (self._require_focus and not game_is_foreground()):
            self._hide()
            return
        x, y, client_w, client_h = rect
        if (client_w, client_h) != self._client:
            self._client = (client_w, client_h)
            self._relayout(client_w, client_h, state)
        self._apply(state)
        self._show()

    # ------------------------------------------------------------------ drawing
    def _draw_frame(self, panel_w, panel_h, scale, pad):
        """Blackened stone plaque with iron framing, ember glow, rivets and corner spikes."""
        c = self._canvas
        radius = max(5, int(9 * scale))

        def plaque(inset, **kw):
            r = max(2, radius - inset)
            return c.create_polygon(
                inset + r, inset, panel_w - inset - r, inset, panel_w - inset, inset + r,
                panel_w - inset, panel_h - inset - r, panel_w - inset - r, panel_h - inset,
                inset + r, panel_h - inset, inset, panel_h - inset - r, inset, inset + r,
                smooth=True, **kw)

        plaque(0, fill=STONE, outline='')
        plaque(0, fill=STONE_GRAIN, outline='', stipple='gray12')
        plaque(max(2, int(3 * scale)), fill='', outline=EMBER_GLOW, width=max(2, int(3 * scale)))
        plaque(max(4, int(5 * scale)), fill='', outline=EMBER, width=1)
        plaque(0, fill='', outline=IRON, width=max(1, int(2 * scale)))
        c.create_line(pad + radius, 1, panel_w - pad - radius, 1, fill=IRON_HIGHLIGHT, width=1)

        spike = max(5, int(9 * scale))
        for points in ((0, 0, spike, 0, 0, spike), (panel_w, 0, panel_w - spike, 0, panel_w, spike),
                       (0, panel_h, spike, panel_h, 0, panel_h - spike),
                       (panel_w, panel_h, panel_w - spike, panel_h, panel_w, panel_h - spike)):
            c.create_polygon(*points, fill=IRON, outline=EMBER, width=1)

        rivet = max(2, int(3 * scale))
        for cx, cy in ((pad + 4, pad + 4), (panel_w - pad - 4, pad + 4),
                       (pad + 4, panel_h - pad - 4), (panel_w - pad - 4, panel_h - pad - 4)):
            c.create_oval(cx - rivet, cy - rivet, cx + rivet, cy + rivet,
                          fill=IRON_LIGHT, outline=IRON_HIGHLIGHT, width=1)

    def _draw_image(self, panel_w, panel_h):
        """Draw the bundled frame image scaled to the panel; False if Pillow or the file is missing."""
        try:
            from PIL import Image, ImageTk
        except ImportError:
            return False
        if not os.path.isfile(FRAME_PATH):
            return False
        try:
            with Image.open(FRAME_PATH) as image:
                image = image.convert('RGBA').resize((panel_w, panel_h), Image.LANCZOS)
            self._frame_image = ImageTk.PhotoImage(image, master=self._root)
            self._canvas.create_image(0, 0, anchor='nw', image=self._frame_image)
            return True
        except Exception:
            return False

    def _relayout(self, client_w, client_h, state):
        import tkinter.font as tkfont
        c = self._canvas
        c.delete('all')
        scale = _scale_for(client_h)
        pad = max(8, int(12 * scale))
        inner = pad + max(6, int(10 * scale))
        gap = max(4, int(8 * scale))
        dot = max(2, int(3 * scale))
        sizes = {name: max(FONT_MIN[name], int(base * scale)) for name, base in FONT_SIZES.items()}
        fonts = {name: tkfont.Font(root=self._root, family=FONT, size=-size, weight='bold')
                 for name, size in sizes.items()}
        line = {name: fonts[name].metrics('linespace') for name in fonts}
        gems = state.gems or tuple((gem_id, 1.0) for gem_id in GEM_ORDER)

        title_w = fonts['title'].measure('KORRIBRR')
        auto_w = fonts['hint'].measure('auto-slow')
        speed_w = fonts['speed'].measure('10.00x')
        hint_w = fonts['hint'].measure('+ / -')
        body_w = fonts['body'].measure('Movement')
        value_w = fonts['body'].measure('10.00x')
        heading_left_w = fonts['heading'].measure('GEMS')
        heading_right_w = fonts['heading'].measure('STAGE 99')
        gem_label_w = max(fonts['gem'].measure(GEM_LABELS.get(gem_id, gem_id)) for gem_id, _ in gems)
        gem_value_w = fonts['gem'].measure('10.00x')
        content_w = max(title_w + gap + auto_w, speed_w + gap + hint_w, body_w + gap + value_w,
                        heading_left_w + gap + heading_right_w,
                        gem_label_w + dot * 2 + gap + gem_value_w)
        text_h = (line['title'] + line['label'] + line['speed'] + line['body']
                  + line['heading'] + len(gems) * line['gem'] + gap * 5)
        frame = _frame_size()
        if frame:
            frame_w, frame_h = frame
            panel_w = min(int(client_w * 0.25), max(int(content_w / 0.76), int(client_w * 0.18)))
            panel_h = int(panel_w * frame_h / frame_w)
            if panel_h > int(client_h * 0.70):
                panel_h = int(client_h * 0.70)
                panel_w = int(panel_h * frame_w / frame_h)
            panel_h = int(panel_h * 0.80)
            inner_x = int(panel_w * 0.17)
            inner_top = int(panel_h * 0.22)
            inner_bottom = int(panel_h * 0.12)
            if inner_top + text_h + inner_bottom > panel_h:
                panel_h = int(text_h / 0.66)
                panel_w = int(panel_h * frame_w / frame_h)
                inner_x = int(panel_w * 0.17)
                inner_top = int(panel_h * 0.22)
        else:
            inner_x = inner
            panel_w = _panel_width(content_w, inner_x, client_w)
            panel_h = pad * 2 + text_h
            inner_top = pad
        x, y = _panel_geometry(client_w, client_h, panel_w, panel_h, self._left, self._top)
        self._win.geometry('%dx%d+%d+%d' % (panel_w, panel_h, x, y))
        if not self._draw_image(panel_w, panel_h):
            self._draw_frame(panel_w, panel_h, scale, pad)

        right = panel_w - inner_x
        y = inner_top
        items = {}
        items['title'] = c.create_text(inner_x, y, text='KORRIBRR', fill=BONE, anchor='nw',
                                       font=(FONT, -sizes['title'], 'bold'))
        items['auto'] = c.create_text(right, y, text='', fill=EMBER_BRIGHT, anchor='ne',
                                      font=(FONT, -sizes['hint'], 'bold'))
        y += line['title'] + gap
        c.create_line(inner_x, y, right, y, fill=EMBER, width=1)
        c.create_polygon(panel_w / 2, y - 3, panel_w / 2 + 3, y, panel_w / 2, y + 3, panel_w / 2 - 3, y,
                         fill=GOLD, outline='')
        y += gap
        items['speed_label'] = c.create_text(inner_x, y, text='SPEED', fill=BONE_DIM, anchor='nw',
                                             font=(FONT, -sizes['label'], 'bold'))
        y += line['label']
        items['speed_shadow'] = c.create_text(inner_x + 2, y + 2, text='', fill=SHADOW, anchor='nw',
                                              font=(FONT, -sizes['speed'], 'bold'))
        items['speed'] = c.create_text(inner_x, y, text='', fill=GOLD, anchor='nw',
                                       font=(FONT, -sizes['speed'], 'bold'))
        items['hint'] = c.create_text(right, y + line['speed'] - line['hint'], text='+ / -', fill=BONE_DIM,
                                      anchor='ne', font=(FONT, -sizes['hint'], 'bold'))
        y += line['speed'] + gap
        items['movement_label'] = c.create_text(inner_x, y, text='Movement', fill=BONE_DIM, anchor='nw',
                                                font=(FONT, -sizes['body'], 'bold'))
        items['movement_value'] = c.create_text(right, y, text='', fill=BONE, anchor='ne',
                                                font=(FONT, -sizes['body'], 'bold'))
        y += line['body'] + gap
        items['heading_left'] = c.create_text(inner_x, y, text='GEMS', fill=BONE_DIM, anchor='nw',
                                              font=(FONT, -sizes['heading'], 'bold'))
        items['heading_right'] = c.create_text(right, y, text='', fill=GOLD, anchor='ne',
                                               font=(FONT, -sizes['heading'], 'bold'))
        y += line['heading'] + gap
        items['gems'] = []
        for gem_id, _ in gems:
            color = GEM_COLORS.get(gem_id, BONE)
            c.create_oval(inner_x, y + line['gem'] / 2 - dot, inner_x + dot * 2, y + line['gem'] / 2 + dot,
                          fill=color, outline='')
            label = c.create_text(inner_x + dot * 2 + gap, y, text=GEM_LABELS.get(gem_id, gem_id),
                                  fill=color, anchor='nw', font=(FONT, -sizes['gem'], 'bold'))
            value = c.create_text(right, y, text='', fill=BONE, anchor='ne',
                                  font=(FONT, -sizes['gem'], 'bold'))
            items['gems'].append((gem_id, label, value))
            y += line['gem']
        self._items = items

    def _apply(self, state):
        c = self._canvas
        speed = format_multiplier(state.speed)
        c.itemconfigure(self._items['speed'], text=speed)
        c.itemconfigure(self._items['speed_shadow'], text=speed)
        c.itemconfigure(self._items['auto'], text='auto-slow' if state.auto_slow else '')
        c.itemconfigure(self._items['movement_value'], text=format_multiplier(state.movement))
        c.itemconfigure(self._items['heading_right'], text='STAGE %d' % state.stage)
        values = dict(state.gems)
        for gem_id, label_id, value_id in self._items['gems']:
            c.itemconfigure(value_id, text=format_multiplier(values.get(gem_id, 1.0)))

    def _show(self):
        if not self._visible:
            self._win.deiconify()
            self._visible = True

    def _hide(self):
        if self._visible:
            self._win.withdraw()
            self._visible = False


def _self_test():
    import time
    sample = OverlayState(active=True, speed=1.25, auto_slow=True, movement=1.5, stage=3,
                          gems=(('gem_damage', 1.5), ('gem_rate_of_fire', 1.5), ('gem_armor', 5.0),
                                ('gem_regen', 5.0), ('gem_holy', 2.0)))
    overlay = Overlay(require_game=False, require_focus=False)
    overlay.start()
    overlay.publish(sample)
    print('overlay self-test: showing for 8 seconds (game rect %r)' % (game_rect(),), flush=True)
    time.sleep(8)
    overlay.stop()
    print('overlay self-test: stopped', flush=True)


if __name__ == '__main__':
    _self_test()
