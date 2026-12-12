"""
Dessine l'icône du Stream Deck (bibliothèque standard uniquement) :
  app/icone.ico          (raccourci Windows, plusieurs tailles)
  app/web/favicon.ico    (onglet du navigateur)
  app/web/icon-192.png, app/web/icon-512.png  (écran d'accueil du téléphone)
Lance :  python app/outils/icone.py
"""
import os
import struct
import zlib

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

TOP, BOTTOM = (0x9A, 0x55, 0xFF), (0x3B, 0x1A, 0x8F)   # dégradé violet
KEY = (0xF4, 0xF0, 0xFF)                                # touches claires
LIVE = (0xFF, 0x4D, 0x5E)                               # touche « live » rouge
KEYS = 3                                                # grille 3 x 3


def _in_rrect(x, y, x0, y0, x1, y1, r):
    if x < x0 or x > x1 or y < y0 or y > y1:
        return False
    cx = min(max(x, x0 + r), x1 - r)
    cy = min(max(y, y0 + r), y1 - r)
    return (x - cx) ** 2 + (y - cy) ** 2 <= r * r


def _sample(x, y, full):
    """Couleur (r, g, b, a) d'un point, coordonnées de 0 à 1."""
    m = 0.0 if full else 0.03
    if not _in_rrect(x, y, m, m, 1 - m, 1 - m, 0.22):
        return None
    t = (x + y) / 2
    col = tuple(TOP[i] + (BOTTOM[i] - TOP[i]) * t for i in range(3))
    a0, a1, gap = 0.19, 0.81, 0.05
    size = (a1 - a0 - gap * (KEYS - 1)) / KEYS
    for i in range(KEYS):
        for j in range(KEYS):
            kx, ky = a0 + i * (size + gap), a0 + j * (size + gap)
            if _in_rrect(x, y, kx, ky, kx + size, ky + size, size * 0.26):
                c = LIVE if (i, j) == (0, 0) else KEY
                if (i, j) != (0, 0):
                    shade = 1 - 0.10 * ((y - ky) / size)  # léger relief
                    c = tuple(v * shade for v in c)
                return c
            # ombre douce sous chaque touche
            if _in_rrect(x, y - 0.012, kx, ky, kx + size, ky + size, size * 0.26):
                col = tuple(v * 0.72 for v in col)
    return col


def render(n, ss=4, full=False):
    rows = []
    for py in range(n):
        row = bytearray()
        for px in range(n):
            r = g = b = a = 0.0
            for sy in range(ss):
                for sx in range(ss):
                    c = _sample((px + (sx + 0.5) / ss) / n, (py + (sy + 0.5) / ss) / n, full)
                    if c:
                        r += c[0]; g += c[1]; b += c[2]; a += 1
            if a:
                row += bytes((int(r / a), int(g / a), int(b / a), int(255 * a / (ss * ss))))
            else:
                row += b"\0\0\0\0"
        rows.append(bytes(row))
    return rows


def png(rows):
    n = len(rows)
    raw = b"".join(b"\0" + r for r in rows)
    chunk = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", n, n, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def ico(images):
    head = struct.pack("<HHH", 0, 1, len(images))
    offset, entries, data = 6 + 16 * len(images), b"", b""
    for n, blob in images:
        entries += struct.pack("<BBBBHHII", n % 256, n % 256, 0, 0, 1, 32, len(blob), offset + len(data))
        data += blob
    return head + entries + data


def main():
    cache = {}
    def get(n, full=False):
        if (n, full) not in cache:
            cache[(n, full)] = png(render(n, 4 if n <= 64 else 3 if n <= 256 else 2, full))
        return cache[(n, full)]
    sizes = [16, 24, 32, 48, 64, 128, 256]
    with open(os.path.join(APP, "icone.ico"), "wb") as f:
        f.write(ico([(n, get(n)) for n in sizes]))
    with open(os.path.join(APP, "web", "favicon.ico"), "wb") as f:
        f.write(ico([(n, get(n)) for n in (16, 32, 48)]))
    for n in (192, 512):  # icônes « écran d'accueil » : sans marge autour
        with open(os.path.join(APP, "web", f"icon-{n}.png"), "wb") as f:
            f.write(get(n, full=True))
    print("icônes créées")


if __name__ == "__main__":
    main()
