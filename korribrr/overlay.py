"""Minimal KORRIBRR overlay: a small, click-through, translucent panel over the game window.

Render-only. It knows nothing about game memory or the gameplay loop; the caller hands it an
immutable OverlayState and it draws that. Tk lives on its own daemon thread, so the gameplay
loop never blocks on window work.

The look is an infernal dungeon plaque: blackened stone, iron framing, ember glow, bone text
and a large gold speed value. The panel background is the bundled `assets/pngs/ui_frame.png`;
gem icons and the radial glow are bundled white PNGs tinted at runtime. Everything is cached,
so rendering is just text and image swaps.

Run the self-test (shows a sample panel for a few seconds):
    python -m korribrr.overlay
"""
import ctypes
import ctypes.wintypes as wt
import os
import threading
import time
from dataclasses import dataclass

from .alert import alert_alpha
from .alert_window import AlertWindow

user32 = ctypes.windll.user32

GWL_EXSTYLE = -20
WS_EX_LAYERED, WS_EX_TRANSPARENT, WS_EX_TOOLWINDOW, WS_EX_NOACTIVATE = 0x80000, 0x20, 0x80, 0x08000000
SW_HIDE, SW_SHOWNOACTIVATE = 0, 4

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
ICON_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        'assets', 'pngs', 'icons')
GLOW_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                         'assets', 'pngs', 'glow.png')
# Font sizes in pixels at the reference height; scaled with the game window.
FONT_SIZES = dict(title=14, speed=42, label=11, hint=11, body=14, heading=12, gem=14)
FONT_MIN = dict(title=9, speed=24, label=7, hint=7, body=9, heading=8, gem=9)
VK_V = 0x56

GEM_ORDER = ('gem_damage', 'gem_rate_of_fire', 'gem_armor', 'gem_regen', 'gem_holy')
GEM_LABELS = {'gem_damage': 'Damage', 'gem_rate_of_fire': 'Rate of Fire', 'gem_armor': 'Armor',
              'gem_regen': 'Regen', 'gem_holy': 'Holy'}
GEM_COLORS = {'gem_damage': '#d84a2a', 'gem_rate_of_fire': '#e06a30', 'gem_armor': '#6a8aa8',
              'gem_regen': '#6a9a5a', 'gem_holy': '#d8c070'}
ICON_PATHS = {'gem_damage': os.path.join(ICON_DIR, 'damage.png'),
              'gem_rate_of_fire': os.path.join(ICON_DIR, 'rate_of_fire.png'),
              'gem_armor': os.path.join(ICON_DIR, 'armor.png'),
              'gem_regen': os.path.join(ICON_DIR, 'regen.png'),
              'gem_holy': os.path.join(ICON_DIR, 'holy.png')}

# Centralized speed colors. Edit these to retune the thresholds.
SPEED_COLORS = dict(below_one='#91BCE0', one='#E4D5BD', below_one_five='#DFB36C',
                    below_two_five='#F7A43B', below_four='#F66B35', four_plus='#FF4646')
GEM_VALUE_COLORS = dict(vanilla='#A69B90', increased='#E9BB6B', decreased='#91BCE0')
GLOW_MS = 300
GLOW_FRAMES = 10

_ROMAN = ((1000, 'M'), (900, 'CM'), (500, 'D'), (400, 'CD'), (100, 'C'), (90, 'XC'),
          (50, 'L'), (40, 'XL'), (10, 'X'), (9, 'IX'), (5, 'V'), (4, 'IV'), (1, 'I'))


@dataclass(frozen=True)
class OverlayState:
    """Everything the overlay draws. Built by the gameplay loop, read by the overlay thread."""
    active: bool = False
    speed: float = 1.0
    auto_slow: bool = False
    auto_slow_reason: str = ''
    auto_slow_target: float = 0.0
    stage: int = 1
    gems: tuple = ()       # ((gem_id, multiplier), ...)


INACTIVE = OverlayState()


def format_multiplier(value):
    return '%.2fx' % value


def _roman(n):
    """Roman numeral for a 1-based stage number (1 -> I, 4 -> IV, 9 -> IX)."""
    n = max(1, int(n))
    out = []
    for value, numeral in _ROMAN:
        while n >= value:
            out.append(numeral)
            n -= value
    return ''.join(out)


def _speed_color(speed):
    """Color for the effective speed, from the centralized SPEED_COLORS table."""
    if speed < 1.0 - 1e-6:
        return SPEED_COLORS['below_one']
    if abs(speed - 1.0) <= 1e-6:
        return SPEED_COLORS['one']
    if speed < 1.5:
        return SPEED_COLORS['below_one_five']
    if speed < 2.5:
        return SPEED_COLORS['below_two_five']
    if speed < 4.0:
        return SPEED_COLORS['below_four']
    return SPEED_COLORS['four_plus']


def _gem_value_color(mult):
    """Vanilla, increased or decreased color for a gem multiplier."""
    if abs(mult - 1.0) <= 1e-6:
        return GEM_VALUE_COLORS['vanilla']
    if mult > 1.0:
        return GEM_VALUE_COLORS['increased']
    return GEM_VALUE_COLORS['decreased']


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


def _tint(image, color):
    """Recolor a white RGBA image to `color`, keeping its alpha."""
    from PIL import Image
    r, g, b = int(color[1:3], 16), int(color[3:5], 16), int(color[5:7], 16)
    tinted = Image.new('RGBA', image.size, (r, g, b, 0))
    tinted.putalpha(image.getchannel('A'))
    return tinted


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

    def alert(self, duration):
        pass

    def clear_alert(self):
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
        self._icon_sources = {}
        self._icon_cache = {}
        self._glow_source = None
        self._glow_cache = {}
        self._glow_items = {}
        self._glow_state = {}
        self._speed_glow_size = (40, 20)
        self._gems_glow_size = (40, 20)
        self._last_speed = None
        self._last_stage = None
        self._last_auto_slow = False
        self._alert_window = None
        self._alert_cmds = []
        self._alert_started = None
        self._alert_duration = 0.0
        self._error = None

    # ------------------------------------------------------------------ public
    def start(self):
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def publish(self, state):
        with self._lock:
            self._latest = state

    def alert(self, duration):
        """Show the low health warning for `duration` real-time seconds (restarts a running one)."""
        with self._lock:
            self._alert_cmds.append(('start', duration))

    def clear_alert(self):
        """Remove any visible low health warning right away."""
        with self._lock:
            self._alert_cmds.append(('clear',))

    def stop(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=1.5)

    # ------------------------------------------------------------------ thread
    def _run(self):
        try:
            _set_dpi_awareness()
            _load_font()
            self._load_assets()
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
            self._alert_window = AlertWindow(FONT_PATH, GLOW_PATH)
            self._alert_window.create()
            self._root.after(0, self._tick)
            self._root.mainloop()
        except Exception as error:
            self._error = error
            print('overlay disabled: %s' % error, flush=True)
        finally:
            if self._alert_window is not None:
                self._alert_window.destroy()
                self._alert_window = None
            root, self._root = self._root, None
            self._win = None
            self._canvas = None
            self._items = None
            self._frame_image = None
            self._icon_sources = {}
            self._icon_cache = {}
            self._glow_source = None
            self._glow_cache = {}
            self._glow_items = {}
            self._glow_state = {}
            self._tk = None
            if root is not None:
                try:
                    root.destroy()
                except Exception:
                    pass

    def _load_assets(self):
        """Load the white icon and glow sources once; tinted variants are cached later."""
        try:
            from PIL import Image
        except ImportError:
            return
        for gem_id, path in ICON_PATHS.items():
            if not os.path.isfile(path):
                continue
            try:
                with Image.open(path) as image:
                    self._icon_sources[gem_id] = image.convert('RGBA').copy()
            except Exception:
                pass
        if os.path.isfile(GLOW_PATH):
            try:
                with Image.open(GLOW_PATH) as image:
                    self._glow_source = image.convert('RGBA').copy()
            except Exception:
                self._glow_source = None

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

    def _step_alert(self, rect, state, commands):
        """Drive the low health warning: independent of the panel and of the v toggle."""
        for command in commands:
            if command[0] == 'start':
                self._alert_started = time.monotonic()
                self._alert_duration = command[1]
            else:
                self._alert_started = None
        window = self._alert_window
        if window is None or window.failed:
            return
        if self._alert_started is None:
            window.hide()
            return
        elapsed = time.monotonic() - self._alert_started
        if elapsed >= self._alert_duration:
            self._alert_started = None
            window.hide()
            return
        if not rect or not state.active or (self._require_focus and not game_is_foreground()):
            window.hide()           # hidden while paused or unfocused; the real-time clock keeps running
            return
        window.show(rect, alert_alpha(elapsed, self._alert_duration))

    def _step(self):
        self._poll_toggle()
        with self._lock:
            state = self._latest
            commands, self._alert_cmds = self._alert_cmds, []
        rect = game_rect()
        if rect is None and not self._require_game:
            rect = (0, 0, self._root.winfo_screenwidth(), self._root.winfo_screenheight())
        self._step_alert(rect, state, commands)
        if not self._enabled:
            self._hide()
            return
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

    def _icon(self, gem_id, size):
        """Tinted, scaled icon for a gem, cached by (gem_id, size); None if unavailable."""
        key = (gem_id, size)
        if key in self._icon_cache:
            return self._icon_cache[key]
        source = self._icon_sources.get(gem_id)
        if source is None:
            return None
        try:
            from PIL import Image, ImageTk
            color = GEM_COLORS.get(gem_id, BONE)
            image = _tint(source, color).resize((size, size), Image.LANCZOS)
            photo = ImageTk.PhotoImage(image, master=self._root)
            self._icon_cache[key] = photo
            return photo
        except Exception:
            return None

    def _glow_frames(self, color, size):
        """Pre-rendered fading glow frames for a color and (w, h) size, cached."""
        key = (color, size)
        if key in self._glow_cache:
            return self._glow_cache[key]
        if self._glow_source is None:
            return None
        try:
            from PIL import Image, ImageTk
            base = _tint(self._glow_source, color).resize(size, Image.LANCZOS)
            alpha = base.getchannel('A')
            frames = []
            for index in range(GLOW_FRAMES):
                level = 255 * (1 - index / (GLOW_FRAMES - 1))
                frame = base.copy()
                frame.putalpha(alpha.point(lambda v, level=level: int(v * level / 255)))
                frames.append(ImageTk.PhotoImage(frame, master=self._root))
            self._glow_cache[key] = frames
            return frames
        except Exception:
            return None

    def _start_glow(self, key, color, size):
        frames = self._glow_frames(color, size)
        if not frames:
            return
        self._glow_state[key] = (time.time(), frames)
        self._canvas.itemconfigure(self._glow_items[key], state='normal')

    def _update_glow(self, key):
        state = self._glow_state.get(key)
        if not state:
            return
        start, frames = state
        elapsed = (time.time() - start) * 1000
        if elapsed >= GLOW_MS:
            self._glow_state.pop(key, None)
            self._canvas.itemconfigure(self._glow_items[key], state='hidden')
            return
        index = min(len(frames) - 1, int(elapsed / GLOW_MS * len(frames)))
        self._canvas.itemconfigure(self._glow_items[key], image=frames[index])

    def _relayout(self, client_w, client_h, state):
        import tkinter.font as tkfont
        c = self._canvas
        c.delete('all')
        self._glow_state = {}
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
        auto_w = fonts['hint'].measure('AUTO-SLOW: BOSS')
        speed_w = fonts['speed'].measure('10.00x')
        hint_w = fonts['hint'].measure('+ / -')
        heading_left_w = fonts['heading'].measure('GEMS')
        heading_right_w = fonts['heading'].measure('STAGE XVIII')
        gem_label_w = max(fonts['gem'].measure(GEM_LABELS.get(gem_id, gem_id)) for gem_id, _ in gems)
        gem_value_w = fonts['gem'].measure('10.00x')
        content_w = max(title_w + gap + auto_w, speed_w + gap + hint_w,
                        heading_left_w + gap + heading_right_w,
                        gem_label_w + line['gem'] + gap + gem_value_w)
        text_h = (line['title'] + line['label'] + line['speed'] + line['hint'] * 2
                  + line['heading'] + len(gems) * line['gem'] + gap * 6)
        frame = _frame_size()
        if frame:
            frame_w, frame_h = frame
            panel_w = min(int(client_w * 0.25), max(int(content_w / 0.76), int(client_w * 0.18)))
            panel_h = int(panel_w * frame_h / frame_w)
            if panel_h > int(client_h * 0.70):
                panel_h = int(client_h * 0.70)
                panel_w = int(panel_h * frame_w / frame_h)
            panel_h = int(panel_h * 0.68)
            content_h = int(text_h / 0.66)
            if content_h < panel_h:
                panel_h = content_h
                panel_w = int(panel_h * frame_w / frame_h)
                if panel_w < int(content_w / 0.66):
                    panel_w = int(content_w / 0.66)
                    panel_h = int(panel_w * frame_h / frame_w)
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
        center = panel_w / 2
        y = inner_top
        items = {}
        # glow items sit above the frame and below the text
        self._glow_items = {
            'speed': c.create_image(center, y, anchor='center', image='', state='hidden'),
            'gems': c.create_image(center, y, anchor='center', image='', state='hidden'),
        }
        items['title'] = c.create_text(center, y, text='KORRIBRR', fill=BONE, anchor='n',
                                       font=(FONT, -sizes['title'], 'bold'))
        items['auto'] = c.create_text(right, y, text='', fill=EMBER_BRIGHT, anchor='ne',
                                      font=(FONT, -sizes['hint'], 'bold'))
        y += line['title'] + gap
        c.create_line(inner_x, y, right, y, fill=EMBER, width=1)
        c.create_polygon(center, y - 3, center + 3, y, center, y + 3, center - 3, y,
                         fill=GOLD, outline='')
        y += gap
        items['speed_label'] = c.create_text(center, y, text='SPEED', fill=BONE_DIM, anchor='n',
                                             font=(FONT, -sizes['label'], 'bold'))
        y += line['label']
        speed_y = y
        items['speed_shadow'] = c.create_text(center + 2, y + 2, text='', fill=SHADOW, anchor='n',
                                              font=(FONT, -sizes['speed'], 'bold'))
        items['speed'] = c.create_text(center, y, text='', fill=GOLD, anchor='n',
                                       font=(FONT, -sizes['speed'], 'bold'))
        y += line['speed'] + gap
        items['hint'] = c.create_text(center, y, text='+ / -', fill=BONE_DIM, anchor='n',
                                      font=(FONT, -sizes['hint'], 'bold'))
        y += line['hint']
        items['target'] = c.create_text(center, y, text='', fill=BONE_DIM, anchor='n',
                                        font=(FONT, -sizes['hint'], 'bold'))
        y += line['hint'] + gap
        c.create_line(inner_x, y, right, y, fill=EMBER, width=1)
        c.create_polygon(center, y - 3, center + 3, y, center, y + 3, center - 3, y,
                         fill=GOLD, outline='')
        y += gap
        items['heading_left'] = c.create_text(inner_x, y, text='GEMS', fill=BONE_DIM, anchor='nw',
                                              font=(FONT, -sizes['heading'], 'bold'))
        items['heading_right'] = c.create_text(right, y, text='', fill=GOLD, anchor='ne',
                                               font=(FONT, -sizes['heading'], 'bold'))
        y += line['heading'] + gap
        gems_y = y
        items['gems'] = []
        icon_size = line['gem']
        for gem_id, _ in gems:
            color = GEM_COLORS.get(gem_id, BONE)
            icon = self._icon(gem_id, icon_size)
            if icon is not None:
                c.create_image(inner_x, y + line['gem'] / 2, anchor='w', image=icon)
                label_x = inner_x + icon_size + gap
            else:
                c.create_oval(inner_x, y + line['gem'] / 2 - dot, inner_x + dot * 2, y + line['gem'] / 2 + dot,
                              fill=color, outline='')
                label_x = inner_x + dot * 2 + gap
            label = c.create_text(label_x, y, text=GEM_LABELS.get(gem_id, gem_id),
                                  fill=color, anchor='nw', font=(FONT, -sizes['gem'], 'bold'))
            value = c.create_text(right, y, text='', fill=BONE, anchor='ne',
                                  font=(FONT, -sizes['gem'], 'bold'))
            items['gems'].append((gem_id, label, value))
            y += line['gem']
        gems_h = len(gems) * line['gem']
        c.coords(self._glow_items['speed'], center, speed_y + line['speed'] / 2)
        c.coords(self._glow_items['gems'], center, gems_y + gems_h / 2)
        self._speed_glow_size = (max(40, int(speed_w * 1.6)), max(20, int(line['speed'] * 2.2)))
        self._gems_glow_size = (max(40, int(panel_w * 0.7)), max(20, int(gems_h * 1.4)))
        self._items = items

    def _apply(self, state):
        c = self._canvas
        speed = format_multiplier(state.speed)
        c.itemconfigure(self._items['speed'], text=speed)
        c.itemconfigure(self._items['speed_shadow'], text=speed)
        color = SPEED_COLORS['below_one'] if state.auto_slow else _speed_color(state.speed)
        c.itemconfigure(self._items['speed'], fill=color)
        if state.auto_slow:
            c.itemconfigure(self._items['hint'], text='AUTO-SLOW: %s' % state.auto_slow_reason.upper())
            c.itemconfigure(self._items['target'], text='Target: %s' % format_multiplier(state.auto_slow_target))
        else:
            c.itemconfigure(self._items['hint'], text='+ / -')
            c.itemconfigure(self._items['target'], text='')
        c.itemconfigure(self._items['heading_right'], text='STAGE %s' % _roman(state.stage))
        values = dict(state.gems)
        for gem_id, label_id, value_id in self._items['gems']:
            mult = values.get(gem_id, 1.0)
            c.itemconfigure(value_id, text=format_multiplier(mult), fill=_gem_value_color(mult))
        self._animate(state)

    def _animate(self, state):
        if self._last_speed is not None:
            if state.speed > self._last_speed + 1e-6:
                self._start_glow('speed', SPEED_COLORS['below_four'], self._speed_glow_size)
            elif state.speed < self._last_speed - 1e-6:
                self._start_glow('speed', SPEED_COLORS['below_one'], self._speed_glow_size)
        if state.auto_slow and not self._last_auto_slow:
            self._start_glow('speed', SPEED_COLORS['below_one'], self._speed_glow_size)
        if self._last_stage is not None and state.stage > self._last_stage:
            self._start_glow('gems', GEM_VALUE_COLORS['increased'], self._gems_glow_size)
        self._last_speed = state.speed
        self._last_stage = state.stage
        self._last_auto_slow = state.auto_slow
        self._update_glow('speed')
        self._update_glow('gems')

    def _show(self):
        if not self._visible:
            self._win.deiconify()
            self._visible = True

    def _hide(self):
        if self._visible:
            self._win.withdraw()
            self._visible = False


def _self_test():
    sample = OverlayState(active=True, speed=1.25, auto_slow=True, auto_slow_reason='boss',
                          auto_slow_target=2.5, stage=3,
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
