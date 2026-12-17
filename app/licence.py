"""
Code d'activation : sans code valide, le Stream Deck est bloqué.

Un code contient un numéro unique, une date de fin (ou « permanent ») et, au choix, l'identifiant du PC autorisé.
Il est signé (Ed25519) avec la clé secrète de la personne qui distribue le Stream Deck : seule la clé PUBLIQUE est ici,
on peut donc vérifier un code mais pas en fabriquer. Les codes se créent avec dev/codes.py.

Ed25519 écrit en Python pur, d'après la RFC 8032 (bibliothèque standard uniquement).
"""
import base64
import datetime
import hashlib
import json
import os
import re
import sys
import threading

PUBLIC_KEY = "c13c9fc04bde226d80309154b388248adde852d1cfd1569698f3edb442aba4e9"  # écrite par dev/codes.py (clé publique, rien de secret)
START = datetime.date(2026, 1, 1)  # les dates de fin sont comptées en jours depuis ce jour
PERMANENT = 0
PREFIX = "SDM-"


class CodeError(ValueError):
    pass


# --------------------------------------------------------------------------- #
#  Ed25519 (RFC 8032)
# --------------------------------------------------------------------------- #
_P = 2 ** 255 - 19
_D = -121665 * pow(121666, _P - 2, _P) % _P
_Q = 2 ** 252 + 27742317777372353535851937790883648493
_SQRT_M1 = pow(2, (_P - 1) // 4, _P)


def _add(a, b):
    x = (a[1] - a[0]) * (b[1] - b[0]) % _P
    y = (a[1] + a[0]) * (b[1] + b[0]) % _P
    c, d = 2 * a[3] * b[3] * _D % _P, 2 * a[2] * b[2] % _P
    e, f, g, h = y - x, d - c, d + c, y + x
    return e * f, g * h, f * g, e * h


def _mul(s, pt):
    out = (0, 1, 1, 0)
    while s > 0:
        if s & 1:
            out = _add(out, pt)
        pt = _add(pt, pt)
        s >>= 1
    return out


def _same(a, b):
    return (a[0] * b[2] - b[0] * a[2]) % _P == 0 and (a[1] * b[2] - b[1] * a[2]) % _P == 0


def _x(y, sign):
    if y >= _P:
        return None
    x2 = (y * y - 1) * pow(_D * y * y + 1, _P - 2, _P)
    if x2 == 0:
        return None if sign else 0
    x = pow(x2, (_P + 3) // 8, _P)
    if (x * x - x2) % _P:
        x = x * _SQRT_M1 % _P
    if (x * x - x2) % _P:
        return None
    return _P - x if (x & 1) != sign else x


_GY = 4 * pow(5, _P - 2, _P) % _P
_GX = _x(_GY, 0)
_G = (_GX, _GY, 1, _GX * _GY % _P)


def _pack(pt):
    zi = pow(pt[2], _P - 2, _P)
    x, y = pt[0] * zi % _P, pt[1] * zi % _P
    return int.to_bytes(y | ((x & 1) << 255), 32, "little")


def _unpack(b):
    if len(b) != 32:
        return None
    y = int.from_bytes(b, "little")
    sign, y = y >> 255, y & ((1 << 255) - 1)
    x = _x(y, sign)
    return None if x is None else (x, y, 1, x * y % _P)


def _h(*parts):
    return int.from_bytes(hashlib.sha512(b"".join(parts)).digest(), "little") % _Q


def _expand(secret):
    h = hashlib.sha512(secret).digest()
    a = int.from_bytes(h[:32], "little") & ((1 << 254) - 8) | (1 << 254)
    return a, h[32:]


def public_key(secret):
    return _pack(_mul(_expand(secret)[0], _G))


def sign(secret, msg):
    a, prefix = _expand(secret)
    pub = _pack(_mul(a, _G))
    r = _h(prefix, msg)
    rb = _pack(_mul(r, _G))
    return rb + int.to_bytes((r + _h(rb, pub, msg) * a) % _Q, 32, "little")


def verify(pub, msg, sig):
    if len(sig) != 64:
        return False
    a, r = _unpack(pub), _unpack(sig[:32])
    s = int.from_bytes(sig[32:], "little")
    if not a or not r or s >= _Q:
        return False
    return _same(_mul(s, _G), _add(r, _mul(_h(sig[:32], pub, msg), a)))


# --------------------------------------------------------------------------- #
#  Codes
# --------------------------------------------------------------------------- #
def pc_id():
    """Identifiant de ce PC (8 caractères, ex. 3F2A-91C0), à donner pour un code réservé à ce PC."""
    raw = ""
    try:
        if sys.platform == "win32":
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography", 0,
                                winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as k:
                raw = winreg.QueryValueEx(k, "MachineGuid")[0]
        else:
            with open("/etc/machine-id") as f:
                raw = f.read().strip()
    except OSError:
        pass
    if not raw:
        import uuid
        raw = str(uuid.getnode())
    h = hashlib.sha256(("streamdeck-mobile:" + raw).encode()).hexdigest()[:8].upper()
    return h[:4] + "-" + h[4:]


def make(secret, number, until=None, pc=None):
    """Crée un code. number = numéro unique (0 à 4294967295), until = date de fin (None = permanent), pc = pc_id()."""
    days = PERMANENT if until is None else (until - START).days
    if until is not None and not 1 <= days <= 65535:
        raise CodeError("date de fin impossible")
    body = bytes([2 if pc else 1]) + int(number).to_bytes(4, "big") + days.to_bytes(2, "big")
    if pc:
        body += bytes.fromhex(pc.replace("-", ""))
    txt = base64.b32encode(body + sign(secret, b"SDM" + body)).decode().rstrip("=")
    return PREFIX + "-".join(txt[i:i + 6] for i in range(0, len(txt), 6))


def read(code, key=None):
    """Code → {"number", "until" (date ou None), "pc" (ou None)}. CodeError si le code n'est pas bon (sans regarder la date)."""
    txt = re.sub(r"[\s\-_.]", "", str(code or "").upper())
    txt = txt[3:] if txt.startswith("SDM") else txt
    txt = txt.translate(str.maketrans("018", "OIB"))  # erreurs de recopie : zéro, un, huit n'existent pas dans le code
    if not 100 <= len(txt) <= 140 or not re.match(r"^[A-Z2-7]+$", txt):
        raise CodeError("ce n'est pas un code d'activation du Stream Deck (vérifie qu'il est complet)")
    try:
        raw = base64.b32decode(txt + "=" * (-len(txt) % 8))
    except ValueError:
        raise CodeError("code abîmé : recopie-le en entier")
    size = {1: 7, 2: 11}.get(raw[0])
    if not size:
        raise CodeError("code inconnu : il vient peut-être d'une version plus récente du Stream Deck")
    if len(raw) != size + 64:
        raise CodeError("code abîmé ou incomplet : recopie-le en entier")
    body, sig = raw[:size], raw[size:]
    key = key or PUBLIC_KEY
    if not key or not verify(bytes.fromhex(key), b"SDM" + body, sig):
        raise CodeError("code refusé : il n'a pas été créé pour ce Stream Deck, ou une lettre est fausse")
    days = int.from_bytes(body[5:7], "big")
    return {"number": int.from_bytes(body[1:5], "big"),
            "until": None if days == PERMANENT else START + datetime.timedelta(days=days),
            "pc": f"{body[7:9].hex().upper()}-{body[9:11].hex().upper()}" if size == 11 else None}


def check(code, today=None, here=None):
    """Comme read(), et vérifie aussi la date de fin et le PC."""
    info = read(code)
    today = today or datetime.date.today()
    if info["until"] and today > info["until"]:
        raise CodeError(f"ce code a expiré le {info['until'].strftime('%d/%m/%Y')}")
    if info["pc"] and info["pc"] != (here or pc_id()):
        raise CodeError("ce code est réservé à un autre PC")
    return info


class Licence:
    """Code d'activation de ce PC : data/licence.json {"code"}, ou la variable STREAMDECK_CODE."""

    def __init__(self, path):
        self.path = path
        self.lock = threading.Lock()
        self.code, self.info, self.error, self.day = "", None, None, None
        try:
            with open(path, encoding="utf-8") as f:
                self.code = str(json.load(f).get("code") or "")
        except (OSError, ValueError, AttributeError):
            pass
        self.code = self.code or os.environ.get("STREAMDECK_CODE", "")
        self._check()

    def _check(self):
        self.day = datetime.date.today()
        try:
            self.info, self.error = (check(self.code), None) if self.code else (None, None)
        except CodeError as e:
            self.info, self.error = None, str(e)

    def ok(self):
        with self.lock:
            if self.day != datetime.date.today():  # une fois par jour : le code a peut-être expiré
                self._check()
            return self.info is not None

    def set(self, code):
        info = check(code)
        with self.lock:
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"code": str(code).strip()}, f)
            os.replace(tmp, self.path)
            self.code, self.info, self.error, self.day = str(code).strip(), info, None, datetime.date.today()
        return self.status()

    def status(self):
        ok = self.ok()
        until = self.info["until"] if ok else None
        return {"ok": ok, "error": self.error, "pc": pc_id(),
                "permanent": ok and until is None, "until": until.isoformat() if until else None,
                "daysLeft": (until - datetime.date.today()).days if until else None}
