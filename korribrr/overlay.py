"""Minimal KORRIBRR overlay: a small, click-through, translucent panel over the game window.

Render-only. It knows nothing about game memory or the gameplay loop; the caller hands it an
immutable OverlayState and it draws that. Tk lives on its own daemon thread, so the gameplay
loop never blocks on window work.

Run the self-test (shows a sample panel for a few seconds):
    python -m korribrr.overlay
"""
import ctypes
import ctypes.wintypes as wt
import math
import threading
from dataclasses import dataclass

user32 = ctypes.windll.user32

GWL_EXSTYLE = -20
WS_EX_LAYERED, WS_EX_TRANSPARENT, WS_EX_TOOLWINDOW, WS_EX_NOACTIVATE = 0x80000, 0x20, 0x80, 0x08000000
SW_HIDE, SW_SHOWNOACTIVATE = 0, 4

KEY = '#010101'            # transparent color key (corners and gaps)
PANEL = '#14141a'
TEXT = '#f2f2f5'
DIM = '#9a9aa6'
PANEL_ALPHA = 0.85
REFERENCE_HEIGHT = 1017.0
MIN_SCALE, MAX_SCALE = 0.6, 2.0
TICK_MS = 33

GEM_ORDER = ('gem_damage', 'gem_reload', 'gem_armor', 'gem_regen', 'gem_holy')
GEM_LABELS = {'gem_damage': 'Damage', 'gem_reload': 'Reload', 'gem_armor': 'Armor',
              'gem_regen': 'Regen', 'gem_holy': 'Holy'}
GEM_COLORS = {'gem_damage': '#ff6b6b', 'gem_reload': '#ffcc66', 'gem_armor': '#7fe3ff',
              'gem_regen': '#7bd88f', 'gem_holy': '#c9a0ff'}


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


def _set_dpi_awareness():
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)      # per-monitor
    except Exception:
        try:
            user32.SetProcessDPIAware()
        except Exception:
            pass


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

    def _step(self):
        with self._lock:
            state = self._latest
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
    def _relayout(self, client_w, client_h, state):
        import tkinter.font as tkfont
        c = self._canvas
        c.delete('all')
        scale = _scale_for(client_h)
        pad = max(6, int(12 * scale))
        gap = max(4, int(8 * scale))
        sizes = dict(title=max(8, int(10 * scale)), speed=max(16, int(28 * scale)),
                     hint=max(7, int(9 * scale)), body=max(9, int(12 * scale)),
                     heading=max(8, int(10 * scale)), gem=max(9, int(12 * scale)))
        fonts = {name: tkfont.Font(root=self._root, family='Segoe UI', size=-size, weight='bold')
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
                        heading_left_w + gap + heading_right_w, gem_label_w + gap + gem_value_w)
        panel_w = min(content_w + pad * 2, int(client_w * 0.25))
        panel_h = (pad * 2 + line['title'] + line['speed'] + line['body'] + line['heading']
                   + len(gems) * line['gem'] + gap * 4)
        x, y = _panel_geometry(client_w, client_h, panel_w, panel_h, self._left, self._top)
        self._win.geometry('%dx%d+%d+%d' % (panel_w, panel_h, x, y))

        radius = max(4, int(8 * scale))
        c.create_polygon(pad + radius, 0, panel_w - pad - radius, 0, panel_w, radius, panel_w,
                         panel_h - radius, panel_w - pad - radius, panel_h, pad + radius, panel_h, 0,
                         panel_h - radius, 0, radius, fill=PANEL, outline='', smooth=True)

        right = panel_w - pad
        y = pad
        items = {}
        items['title'] = c.create_text(pad, y, text='KORRIBRR', fill=TEXT, anchor='nw',
                                       font=('Segoe UI', -sizes['title'], 'bold'))
        items['auto'] = c.create_text(right, y, text='', fill=DIM, anchor='ne',
                                      font=('Segoe UI', -sizes['hint'], 'bold'))
        y += line['title'] + gap
        items['speed'] = c.create_text(pad, y, text='', fill=TEXT, anchor='nw',
                                       font=('Segoe UI', -sizes['speed'], 'bold'))
        items['hint'] = c.create_text(right, y + line['speed'] - line['hint'], text='+ / -', fill=DIM,
                                      anchor='ne', font=('Segoe UI', -sizes['hint'], 'bold'))
        y += line['speed'] + gap
        items['movement_label'] = c.create_text(pad, y, text='Movement', fill=DIM, anchor='nw',
                                                font=('Segoe UI', -sizes['body'], 'bold'))
        items['movement_value'] = c.create_text(right, y, text='', fill=TEXT, anchor='ne',
                                                font=('Segoe UI', -sizes['body'], 'bold'))
        y += line['body'] + gap
        items['heading_left'] = c.create_text(pad, y, text='GEMS', fill=DIM, anchor='nw',
                                              font=('Segoe UI', -sizes['heading'], 'bold'))
        items['heading_right'] = c.create_text(right, y, text='', fill=DIM, anchor='ne',
                                               font=('Segoe UI', -sizes['heading'], 'bold'))
        y += line['heading'] + gap
        items['gems'] = []
        for gem_id, _ in gems:
            label = c.create_text(pad, y, text=GEM_LABELS.get(gem_id, gem_id),
                                  fill=GEM_COLORS.get(gem_id, TEXT), anchor='nw',
                                  font=('Segoe UI', -sizes['gem'], 'bold'))
            value = c.create_text(right, y, text='', fill=TEXT, anchor='ne',
                                  font=('Segoe UI', -sizes['gem'], 'bold'))
            items['gems'].append((gem_id, label, value))
            y += line['gem']
        self._items = items

    def _apply(self, state):
        c = self._canvas
        c.itemconfigure(self._items['speed'], text=format_multiplier(state.speed))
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
                          gems=(('gem_damage', 1.5), ('gem_reload', 1.5), ('gem_armor', 5.0),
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
