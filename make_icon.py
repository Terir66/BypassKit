# -*- coding: utf-8 -*-
"""Генерация иконки app.ico в стиле Happ: индиго-градиент и белый знак «H»."""
import os
from PIL import Image, ImageDraw, ImageFilter

ROOT = os.path.dirname(os.path.abspath(__file__))
S = 1024

LOGO_POLYS = [
    [(12.2983, 4.41131), (1.79344, 14.9383), (4.19455, 0), (13.1987, 0)],
    [(13.5989, 4.81234), (3.09405, 15.3393), (0, 34.5887), (10.5048, 24.0617), (10.7305, 22.6581),
     (12.0982, 22.6581), (18.7012, 16.0411), (11.794, 16.0411)],
    [(18.4011, 34.1877), (28.906, 23.6607), (32, 4.41131), (21.4952, 14.9383), (21.2695, 16.3419),
     (19.9018, 16.3419), (13.2988, 22.9589), (20.206, 22.9589)],
    [(30.3066, 4.41131), (19.8018, 14.9383), (22.2029, 0), (31.207, 0)],
    [(1.59335, 34.5887), (12.0982, 24.0617), (9.69709, 39), (0.692936, 39)],
    [(19.6017, 34.5887), (30.1065, 24.0617), (27.7054, 39), (18.7012, 39)],
]


def lerp(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t + 0.5) for i in range(3))


# фон: вертикальный индиго-градиент
grad = Image.new("RGBA", (S, S))
px = grad.load()
top, bottom = (116, 119, 214), (72, 75, 152)
for y in range(S):
    col = lerp(top, bottom, y / (S - 1)) + (255,)
    for x in range(S):
        px[x, y] = col
mask = Image.new("L", (S, S), 0)
ImageDraw.Draw(mask).rounded_rectangle((44, 44, S - 44, S - 44), radius=228, fill=255)
bg = Image.new("RGBA", (S, S), (0, 0, 0, 0))
bg.paste(grad, (0, 0), mask)

# мягкий блик сверху
glow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
ImageDraw.Draw(glow).ellipse((-240, -560, S + 240, 420), fill=(255, 255, 255, 46))
glow = glow.filter(ImageFilter.GaussianBlur(46))
bg = Image.alpha_composite(bg, Image.composite(glow, Image.new("RGBA", (S, S), (0, 0, 0, 0)), mask))

# знак «H»
scale = 13.4
w_logo, h_logo = 32 * scale, 39 * scale
ox, oy = (S - w_logo) / 2, (S - h_logo) / 2 - 6


def poly_px(poly, dy=0):
    return [(ox + x * scale, oy + y * scale + dy) for x, y in poly]


shadow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
sd = ImageDraw.Draw(shadow)
for poly in LOGO_POLYS:
    sd.polygon(poly_px(poly, 16), fill=(20, 20, 60, 110))
shadow = shadow.filter(ImageFilter.GaussianBlur(14))
bg = Image.alpha_composite(bg, Image.composite(shadow, Image.new("RGBA", (S, S), (0, 0, 0, 0)), mask))

fg = Image.new("RGBA", (S, S), (0, 0, 0, 0))
fd = ImageDraw.Draw(fg)
for poly in LOGO_POLYS:
    fd.polygon(poly_px(poly), fill=(255, 255, 255, 255))
bg = Image.alpha_composite(bg, fg)

out = bg.resize((256, 256), Image.LANCZOS)
assets = os.path.join(ROOT, "assets")
os.makedirs(assets, exist_ok=True)
out.resize((88, 88), Image.LANCZOS).save(os.path.join(assets, "logo_88.png"))
out.resize((44, 44), Image.LANCZOS).save(os.path.join(assets, "logo_44.png"))
ico_path = os.path.join(ROOT, "app.ico")
out.save(ico_path, format="ICO", sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (24, 24), (16, 16)])
print("icon saved:", ico_path, os.path.getsize(ico_path))
