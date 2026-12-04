"""Generate the overlay's white icon PNGs and radial glow PNG with Pillow.

The icons are white with alpha so the overlay can tint them to each gem's color at runtime.
Run once (or after changing the shapes):
    python tools/make_overlay_assets.py
"""
import math
import os

from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
ICON_DIR = os.path.join(ROOT, 'assets', 'pngs', 'icons')
GLOW_PATH = os.path.join(ROOT, 'assets', 'pngs', 'glow.png')
SIZE = 128


def _canvas():
    return Image.new('RGBA', (SIZE, SIZE), (0, 0, 0, 0))


def _save(image, name):
    os.makedirs(ICON_DIR, exist_ok=True)
    path = os.path.join(ICON_DIR, name)
    image.save(path)
    print('wrote', path)


def damage():
    image = _canvas()
    d = ImageDraw.Draw(image)
    d.polygon([(20, 100), (28, 108), (100, 36), (92, 28)], fill='white')
    d.polygon([(108, 100), (100, 108), (28, 36), (36, 28)], fill='white')
    d.line([(20, 100), (12, 108)], fill='white', width=6)
    d.line([(108, 100), (116, 108)], fill='white', width=6)
    d.ellipse([(6, 102), (18, 114)], fill='white')
    d.ellipse([(110, 102), (122, 114)], fill='white')
    _save(image, 'damage.png')


def rate_of_fire():
    image = _canvas()
    d = ImageDraw.Draw(image)
    d.polygon([(72, 8), (36, 70), (60, 70), (52, 120), (92, 54), (66, 54)], fill='white')
    _save(image, 'rate_of_fire.png')


def armor():
    image = _canvas()
    d = ImageDraw.Draw(image)
    d.polygon([(64, 8), (112, 28), (104, 78), (64, 120), (24, 78), (16, 28)], fill='white')
    d.rectangle([(58, 36), (70, 92)], fill=(0, 0, 0, 0))
    d.rectangle([(40, 52), (88, 64)], fill=(0, 0, 0, 0))
    _save(image, 'armor.png')


def regen():
    image = _canvas()
    d = ImageDraw.Draw(image)
    d.ellipse([(16, 24), (64, 72)], fill='white')
    d.ellipse([(64, 24), (112, 72)], fill='white')
    d.polygon([(16, 56), (112, 56), (64, 120)], fill='white')
    _save(image, 'regen.png')


def holy():
    image = _canvas()
    d = ImageDraw.Draw(image)
    d.ellipse([(40, 40), (88, 88)], fill='white')
    for i in range(8):
        a = i * math.pi / 4
        x0 = 64 + 30 * math.cos(a)
        y0 = 64 + 30 * math.sin(a)
        x1 = 64 + 56 * math.cos(a)
        y1 = 64 + 56 * math.sin(a)
        d.line([(x0, y0), (x1, y1)], fill='white', width=6)
    _save(image, 'holy.png')


def glow():
    gradient = Image.radial_gradient('L').resize((SIZE, SIZE))
    alpha = gradient.point(lambda v: 255 - v)
    image = Image.new('RGBA', (SIZE, SIZE), (255, 255, 255, 0))
    image.putalpha(alpha)
    os.makedirs(os.path.dirname(GLOW_PATH), exist_ok=True)
    image.save(GLOW_PATH)
    print('wrote', GLOW_PATH)


if __name__ == '__main__':
    damage()
    rate_of_fire()
    armor()
    regen()
    holy()
    glow()
