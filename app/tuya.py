"""
Lampes Wi-Fi Tuya (LSC Smart Connect, Smart Life…), pilotées sur le réseau local : protocole Tuya 3.5 (TCP 6668, AES-128-GCM).
Bibliothèque standard uniquement, donc AES est écrit ici (les messages font une centaine d'octets).
La clé de chaque lampe se récupère UNE fois auprès de Tuya (compte développeur) : Cloud.local_key().
"""
import colorsys
import hashlib
import hmac
import json
import os
import select
import socket
import struct
import threading
import time
import urllib.error
import urllib.request

import hue

PORT = 6668
PREFIX, SUFFIX = b"\x00\x00\x66\x99", b"\x00\x00\x99\x66"
START, RESP, FINISH, CONTROL, STATUS, QUERY = 3, 4, 5, 0x0d, 8, 0x10
UDP_KEY = hashlib.md5(b"yGAdlopoPVldABfn").digest()  # clé publique des annonces, la même pour tous les appareils
CLOUD = {"eu": "https://openapi.tuyaeu.com", "eu-w": "https://openapi-weaz.tuyaeu.com"}


class TuyaError(hue.HueError):  # même traitement que les erreurs Hue
    pass


class Slow(TuyaError):
    """Connectée mais muette : ça arrive de temps en temps, un deuxième essai suffit."""


# --------------------------------------------------------------------------- #
#  AES-128 (chiffrement seul, suffisant pour GCM)
# --------------------------------------------------------------------------- #
def _x2(a):
    return ((a << 1) ^ 0x1b) & 0xff if a & 0x80 else a << 1


def _make_sbox():
    box, p, q = [0x63] * 256, 1, 1
    while True:
        p ^= _x2(p)
        q ^= q << 1
        q ^= q << 2
        q ^= q << 4
        q &= 0xff
        if q & 0x80:
            q ^= 0x09
        x = q
        for n in (1, 2, 3, 4):
            x ^= ((q << n) | (q >> (8 - n))) & 0xff
        box[p] = x ^ 0x63
        if p == 1:
            return bytes(box)


SBOX = _make_sbox()


class AES:
    def __init__(self, key):
        if len(key) != 16:
            raise TuyaError("clé de lampe invalide (16 caractères attendus)")
        w, rcon = [list(key[i:i + 4]) for i in range(0, 16, 4)], 1
        for i in range(4, 44):
            t = list(w[i - 1])
            if i % 4 == 0:
                t = [SBOX[b] for b in t[1:] + t[:1]]
                t[0] ^= rcon
                rcon = _x2(rcon)
            w.append([a ^ b for a, b in zip(w[i - 4], t)])
        self.rk = [sum(w[i:i + 4], []) for i in range(0, 44, 4)]

    def block(self, data):
        s = [a ^ b for a, b in zip(data, self.rk[0])]
        for r in range(1, 11):
            s = [SBOX[s[(i + 4 * (i % 4)) % 16]] for i in range(16)]  # SubBytes + ShiftRows
            if r < 10:
                o = []
                for c in range(0, 16, 4):
                    a = s[c:c + 4]
                    t = a[0] ^ a[1] ^ a[2] ^ a[3]
                    o += [a[i] ^ t ^ _x2(a[i] ^ a[(i + 1) % 4]) for i in range(4)]
                s = o
            s = [a ^ b for a, b in zip(s, self.rk[r])]
        return bytes(s)


def _ghash(h, data):
    y = 0
    for i in range(0, len(data), 16):
        x, v, y = y ^ int.from_bytes(data[i:i + 16], "big"), h, 0
        for bit in range(127, -1, -1):
            if x >> bit & 1:
                y ^= v
            v = v >> 1 ^ (0xe1 << 120 if v & 1 else 0)
    return y.to_bytes(16, "big")


def _xor(a, b):
    return bytes(x ^ y for x, y in zip(a, b))


def _gcm(key, iv, data, aad, decrypt=False):
    """Renvoie (texte transformé, étiquette d'authenticité)."""
    aes = AES(key)
    out = b"".join(_xor(data[i:i + 16], aes.block(iv + struct.pack(">I", i // 16 + 2))) for i in range(0, len(data), 16))
    cipher = data if decrypt else out

    def pad(b):
        return b + b"\0" * (-len(b) % 16)
    g = _ghash(int.from_bytes(aes.block(b"\0" * 16), "big"), pad(aad) + pad(cipher) + struct.pack(">QQ", len(aad) * 8, len(cipher) * 8))
    return out, _xor(g, aes.block(iv + b"\0\0\0\1"))


# --------------------------------------------------------------------------- #
#  Messages 3.5 : préfixe | en-tête | IV 12 | texte chiffré | étiquette 16 | suffixe
# --------------------------------------------------------------------------- #
def pack(key, seq, cmd, payload):
    head = struct.pack(">HIII", 0, seq, cmd, len(payload) + 28)
    iv = os.urandom(12)
    data, tag = _gcm(key, iv, payload, head)
    return PREFIX + head + iv + data + tag + SUFFIX


def unpack(key, frame):
    """Un message entier → (commande, contenu)."""
    if len(frame) < 50 or frame[:4] != PREFIX or frame[-4:] != SUFFIX:
        raise TuyaError("réponse illisible")
    data, tag = _gcm(key, frame[18:30], frame[30:-20], frame[4:18], True)
    if not hmac.compare_digest(tag, frame[-20:-4]):
        raise TuyaError("clé de lampe refusée (elle change quand on réassocie la lampe)")
    return struct.unpack(">I", frame[10:14])[0], data


def _json(data):
    i, j = data.find(b"{"), data.rfind(b"}")
    try:
        return json.loads(data[i:j + 1]) if i >= 0 else {}
    except ValueError:
        return {}


class Device:
    """Une connexion à une lampe. `with Device(ip, clé) as d: d.status() ; d.set({"20": True})`"""

    def __init__(self, host, key, timeout=5, port=PORT):
        self.real = key.encode("latin-1") if isinstance(key, str) else key
        self.key, self.seq, self.buf, self.timeout = self.real, 0, b"", timeout
        AES(self.real)
        try:
            self.sock = socket.create_connection((host, port), timeout)
        except OSError as e:
            raise TuyaError(f"la lampe ne répond pas ({host})") from e
        try:
            self._session()
        except Exception:
            self.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()

    def close(self):
        self.sock.close()

    def _send(self, cmd, payload):
        self.seq += 1
        try:
            self.sock.sendall(pack(self.key, self.seq, cmd, payload))
        except OSError as e:
            raise TuyaError("connexion à la lampe perdue") from e

    def _recv(self, end):
        while True:
            if len(self.buf) >= 18:
                size = struct.unpack(">I", self.buf[14:18])[0]
                if self.buf[:4] != PREFIX or size > 65536:
                    raise TuyaError("cette lampe n'utilise pas le protocole 3.5")
                if len(self.buf) >= size + 22:
                    frame, self.buf = self.buf[:size + 22], self.buf[size + 22:]
                    return unpack(self.key, frame)
            left = end - time.monotonic()
            if left <= 0:
                raise Slow("la lampe n'a pas répondu à temps")
            self.sock.settimeout(left)
            try:
                part = self.sock.recv(4096)
            except socket.timeout:
                continue
            except OSError as e:
                raise TuyaError("connexion à la lampe perdue") from e
            if not part:
                raise TuyaError("la lampe a coupé la connexion (clé incorrecte, ou trop d'applis connectées)")
            self.buf += part

    def _drain(self):
        """Jette les annonces reçues depuis la dernière commande : sinon l'une d'elles passerait pour la réponse à la
        suivante. Signale aussi une connexion que la lampe a fermée entre-temps."""
        while select.select([self.sock], [], [], 0)[0]:
            try:
                part = self.sock.recv(4096)
            except OSError:
                part = b""
            if not part:
                raise TuyaError("connexion à la lampe perdue")
            self.buf += part
        while len(self.buf) >= 18:
            size = struct.unpack(">I", self.buf[14:18])[0] + 22
            if len(self.buf) < size:
                break
            self.buf = self.buf[size:]

    def _wait(self, *cmds):
        end = time.monotonic() + self.timeout
        while True:
            cmd, data = self._recv(end)
            if cmd in cmds:
                return cmd, data

    def _session(self):
        mine = os.urandom(16)
        self._send(START, mine)
        data = self._wait(RESP)[1]
        data = data[4:] if len(data) >= 52 else data  # code retour en tête
        theirs, proof = data[:16], data[16:48]
        if not hmac.compare_digest(hmac.new(self.real, mine, hashlib.sha256).digest(), proof):
            raise TuyaError("clé de lampe refusée (elle change quand on réassocie la lampe)")
        self._send(FINISH, hmac.new(self.real, theirs, hashlib.sha256).digest())
        self.key = _gcm(self.real, mine[:12], _xor(mine, theirs), b"")[0]

    def status(self):
        """État de la lampe : {"20": allumée, "21": mode, "22": luminosité 10-1000, "23": blanc 0-1000, "24": couleur}."""
        self._drain()
        self._send(QUERY, b"{}")
        r = _json(self._wait(QUERY)[1])
        return r.get("dps") or (r.get("data") or {}).get("dps") or {}

    def set(self, dps):
        self._drain()
        body = json.dumps({"protocol": 5, "t": int(time.time()), "data": {"dps": dps}}, separators=(",", ":")).encode()
        self._send(CONTROL, b"3.5" + b"\0" * 12 + body)
        cmd, data = self._wait(CONTROL, STATUS)
        if cmd == CONTROL and len(data) >= 4 and data[:3] == b"\0\0\0" and data[3]:
            raise TuyaError("la lampe a refusé la commande")


# --------------------------------------------------------------------------- #
#  Recherche sur le réseau : on demande, les appareils 3.5 répondent en UDP 7000
# --------------------------------------------------------------------------- #
def search(seconds=8):
    """[{"id", "uuid", "ip", "version"}] des appareils Tuya 3.5 du réseau."""
    return scan(seconds)[0]


def _listen(port):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        s.bind(("", port))
        return s
    except OSError:
        s.close()
        return None


def scan(seconds=8):
    """(appareils 3.5, adresses des appareils Tuya plus anciens : ils s'annoncent seuls toutes les ~5 s en UDP 6666 / 6667)."""
    t = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        t.connect(("192.168.0.1", 9))  # n'envoie rien : donne juste l'adresse de ce PC
        me = t.getsockname()[0]
    except OSError as e:
        raise TuyaError("pas de réseau local") from e
    finally:
        t.close()
    found, old = {}, set()
    s = _listen(7000)
    if not s:
        raise TuyaError("le port 7000 est déjà utilisé sur ce PC")
    socks = [s] + [x for x in (_listen(6666), _listen(6667)) if x]
    try:
        end, ask = time.monotonic() + seconds, 0
        while time.monotonic() < end:
            if time.monotonic() >= ask:
                ask = time.monotonic() + 3
                msg = pack(UDP_KEY, 1, 0x25, json.dumps({"from": "app", "ip": me}).encode())
                for dst in (me.rsplit(".", 1)[0] + ".255", "255.255.255.255"):
                    try:
                        s.sendto(msg, (dst, 7000))
                    except OSError:
                        pass
            for x in select.select(socks, [], [], 0.5)[0]:
                try:
                    data, addr = x.recvfrom(4096)
                    if data[:4] == b"\x00\x00\x55\xaa":
                        old.add(addr[0])
                        continue
                    r = _json(unpack(UDP_KEY, data)[1])
                except (TuyaError, OSError):
                    continue
                if r.get("gwId"):
                    found[r["gwId"]] = {"id": str(r["gwId"]), "uuid": str(r.get("uuid") or r["gwId"]), "ip": addr[0], "version": str(r.get("version"))}
    finally:
        for x in socks:
            x.close()
    return list(found.values()), sorted(old - {d["ip"] for d in found.values()} - {me})


# --------------------------------------------------------------------------- #
#  Nuage Tuya : uniquement pour récupérer les clés
# --------------------------------------------------------------------------- #
class Cloud:
    def __init__(self, access_id, secret, region="eu"):
        self.id, self.secret, self.host, self.token = access_id, secret, CLOUD[region], ""
        self.token = self.get("/v1.0/token?grant_type=1")["access_token"]

    def get(self, path):
        now = str(int(time.time() * 1000))
        text = self.id + self.token + now + "GET\n" + hashlib.sha256(b"").hexdigest() + "\n\n" + path
        sign = hmac.new(self.secret.encode(), text.encode(), hashlib.sha256).hexdigest().upper()
        head = {"client_id": self.id, "sign": sign, "t": now, "sign_method": "HMAC-SHA256"}
        if self.token:
            head["access_token"] = self.token
        try:
            with urllib.request.urlopen(urllib.request.Request(self.host + path, headers=head), timeout=15) as r:
                d = json.loads(r.read().decode("utf-8"))
        except (OSError, ValueError) as e:
            raise TuyaError(f"Tuya est injoignable ({getattr(e, 'reason', e)})") from e
        if not d.get("success"):
            raise TuyaError(ERRORS.get(d.get("code")) or f"Tuya répond : {d.get('msg')} (code {d.get('code')})")
        return d["result"]

    def local_key(self, device_id):
        """(nom, clé) d'un appareil."""
        r = self.get("/v1.0/devices/" + device_id)
        if not r.get("local_key"):
            raise TuyaError("Tuya n'a pas donné la clé de cet appareil")
        return r.get("name") or "Lampe", r["local_key"]


# --------------------------------------------------------------------------- #
#  Les lampes du Stream Deck. data/tuya.json : {uuid: {"id", "name", "key", "ip"}}
#  uuid = numéro gravé dans la lampe : il ne change pas quand on la réassocie (contrairement à l'id et à la clé).
#  Une cible s'écrit "lsc:<uuid>" ou "lsc:all", et "lsc:<uuid>-tige" / "lsc:<uuid>-base" pour un lampadaire en deux parties. Mêmes actions que les lampes Hue, sauf scène et arc-en-ciel.
# --------------------------------------------------------------------------- #
WHITE_TEMP = {"chaud": 0, "neutre": 500, "froid": 1000}
WHITE_RGB = {"chaud": "#ffb46b", "neutre": "#ffe4ce", "froid": "#ffffff"}  # lampes sans vrai blanc réglable
ERRORS = {1004: "Access ID ou Access Secret incorrect", 2009: "Access ID incorrect", 1106: "accès refusé : relie ton compte Smart Life au projet (Devices › Link App Account)",
          28841002: "l'abonnement IoT Core a expiré : prolonge l'essai gratuit (Service API › IoT Core)",
          28841105: "le projet n'a pas accès à IoT Core : ajoute-le dans Service API"}


def to_hsv(color, bri=None):
    """#rrggbb + luminosité % → texte Tuya hhhhssssvvvv (hexadécimal)."""
    h, s, v = colorsys.rgb_to_hsv(*(int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)))
    v = bri * 10 if bri else max(10, round(v * 1000))
    return f"{round(h * 360) % 360:04x}{round(s * 1000):04x}{v:04x}"


def _hsv_ok(v):
    try:
        return isinstance(v, str) and len(v) == 12 and int(v, 16) >= 0
    except ValueError:
        return False


def switch_of(dps):
    return next((k for k in ("20", "1") if isinstance(dps.get(k), bool)), None)


def level_of(dps):
    sw = switch_of(dps)
    if not sw:
        return None
    if dps.get("21") == "colour" and _hsv_ok(dps.get("24")) or "22" not in dps and _hsv_ok(dps.get("24")):
        bri = int(dps["24"][8:], 16)
    else:
        bri = dps.get("22") if isinstance(dps.get("22"), int) else 1000
    return {"on": dps[sw], "bri": max(1, min(100, round(bri / 10))) if dps[sw] else 0}


def color_of(dps):
    """Couleur affichable #rrggbb (à pleine luminosité), "" si la lampe est en blanc, None si elle ne gère pas la couleur."""
    if not _hsv_ok(dps.get("24")):
        return None
    if dps.get("21") != "colour":
        return ""
    h, s = int(dps["24"][:4], 16), int(dps["24"][4:8], 16)
    return "#" + "".join(f"{round(c * 255):02x}" for c in colorsys.hsv_to_rgb(h % 360 / 360, min(1, s / 1000), 1))


def build(dps, a):
    """Action du Stream Deck → réglages à envoyer, d'après ce que la lampe sait faire (dps = son état)."""
    sw, do = switch_of(dps), a["do"]
    if not sw:
        raise TuyaError("cet appareil n'a pas d'interrupteur reconnu")
    if do in ("on", "off"):
        return {sw: do == "on"}
    out, can_color = {sw: True}, "24" in dps
    if do == "color":
        if not can_color:
            raise TuyaError("cette lampe ne gère pas les couleurs")
        bri = a.get("bri") or (level_of({**dps, sw: True}) or {}).get("bri")
        out.update({"21": "colour", "24": to_hsv(a["color"], bri)})
    elif do == "white":
        if "22" in dps:
            out["21"] = "white"
            if a.get("bri"):
                out["22"] = a["bri"] * 10
            if "23" in dps:
                out["23"] = WHITE_TEMP[a["white"]]
        elif can_color:
            bri = a.get("bri") or (level_of({**dps, sw: True}) or {}).get("bri")
            out.update({"21": "colour", "24": to_hsv(WHITE_RGB[a["white"]], bri)})
        else:
            raise TuyaError("cet appareil n'a pas de réglage de blanc")
    elif do == "bri":
        if can_color and _hsv_ok(dps["24"]) and (dps.get("21") == "colour" or "22" not in dps):
            out.update({"21": "colour", "24": dps["24"][:8] + f"{a['bri'] * 10:04x}"})
        elif "22" in dps:
            out["22"] = a["bri"] * 10
        else:
            raise TuyaError("cet appareil n'a pas de réglage de luminosité")
    return out


# Lampadaire LSC « Floor lamp » : tige et base se règlent à part (20 = interrupteur général). Chaque partie est vue comme
# une lampe normale : {réglage normal: réglage réel}.
PARTS = {"tige": {"20": "101", "21": "21", "24": "24"}, "base": {"20": "102", "21": "106", "24": "105"}}


def has_parts(dps):
    return all(isinstance(dps.get(k), bool) for k in ("20", "101", "102")) and "105" in dps and "106" in dps


def part_view(dps, part):
    v = {k: dps.get(real) for k, real in PARTS[part].items()}
    v["20"] = dps["20"] and v["20"]
    if not _hsv_ok(v["24"]):  # base jamais réglée : l'appli n'a encore rien enregistré
        v["24"] = "000003e803e8"
    return v


def lamp_view(dps, part=None):
    """[(état normalisé)] de la partie demandée, ou de toutes les parties."""
    if has_parts(dps):
        return [part_view(dps, p) for p in ([part] if part else PARTS)]
    if part and dps:
        raise TuyaError("cette lampe n'a pas de base séparée")
    return [dps]


def lamp_level(dps, part=None):
    """{"on", "bri", "color"?} de la lampe ou d'une de ses parties ; None si inconnu."""
    views = lamp_view(dps, part)
    views = [v for v in views if (level_of(v) or {}).get("on")] or views  # les parties allumées décident
    lv = [x for x in map(level_of, views) if x]
    if not lv:
        return None
    out = {"on": lv[0]["on"], "bri": round(sum(x["bri"] for x in lv) / len(lv))}
    if color_of(views[0]) is not None:
        out["color"] = color_of(views[0])
    if not part and has_parts(dps):
        out["parts"] = {p: lamp_level(dps, p) for p in PARTS}
    return out


def lamp_build(dps, a, part=None):
    """Comme build(), pour une lampe entière ou une partie."""
    if not has_parts(dps):
        lamp_view(dps, part)
        return build(dps, a)
    lit = [p for p in PARTS if dps[PARTS[p]["20"]]]
    if not part and a["do"] == "off":
        return {"20": False}
    if part:
        todo = [part]
    elif a["do"] == "on":
        todo = lit or list(PARTS)
    else:  # couleur, luminosité : une partie éteinte exprès le reste
        todo = lit or list(PARTS)
    out = {}
    for p in todo:
        out.update({PARTS[p][k]: v for k, v in build(part_view(dps, p), a).items()})
    if a["do"] != "off" and not dps["20"]:  # lampe éteinte : ne rallume que ce qui est demandé
        out["20"] = True
        if part:
            out.update({PARTS[p]["20"]: False for p in PARTS if p != part})
    return out


class Lamp:
    """Une lampe connue : connexion gardée ouverte et dernier état lu."""

    def __init__(self, uid, info):
        self.uid, self.info = uid, info
        self.lock = threading.Lock()  # une seule commande à la fois par lampe
        self.dev, self.dps, self.error = None, {}, None
        self.t = self.retry_t = 0
        self.busy = self.gone = False

    def close(self):
        if self.dev:
            self.dev.close()
            self.dev = None

    def run(self, fn):
        """fn(appareil) sous verrou ; une connexion coupée entre-temps est rouverte une fois."""
        with self.lock:
            if self.gone:
                raise TuyaError("lampe oubliée")
            fresh, slow = self.dev is None, False
            try:
                while True:
                    try:
                        if not self.dev:
                            self.dev = Device(self.info["ip"], self.info["key"], timeout=3, port=self.info.get("port", PORT))
                            if not self.dps:
                                self.dps = self.dev.status()
                        fn(self.dev)
                        break
                    except TuyaError as e:
                        self.close()
                        if fresh and (slow or not isinstance(e, Slow)):
                            raise
                        fresh, slow = True, slow or isinstance(e, Slow)
            except TuyaError as e:
                self.error, self.retry_t = str(e), time.time() + 10
                raise
            self.error, self.t = None, time.time()

    def read(self):
        def fn(dev):
            self.dps = {**self.dps, **dev.status()}
        self.run(fn)

    def act(self, make):
        """make(état) → réglages à envoyer (ValueError / TuyaError de réglage : la connexion reste bonne)."""
        problem = []

        def fn(dev):
            try:
                dps = make(self.dps)
            except TuyaError as e:
                problem.append(e)
                return
            # Lampadaire : la couleur de la base (105) est ignorée si l'interrupteur général (20) est dans le même message
            first = {k: v for k, v in dps.items() if isinstance(v, bool)} if "20" in dps and "105" in dps else {}
            for part in (first, {k: v for k, v in dps.items() if k not in first}):
                if part:
                    dev.set(part)
            self.dps = {**self.dps, **dps}
        self.run(fn)
        if problem:
            raise problem[0]


ENTROPY = b"streamdeck-mobile:tuya"


def _dpapi(data, encrypt):
    """Chiffrement Windows (DPAPI) : seul ce compte Windows, sur ce PC, peut relire. OSError ailleurs."""
    if os.name != "nt":
        raise OSError("mémorisation possible seulement sous Windows")
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    def blob(b):
        buf = ctypes.create_string_buffer(b, len(b))
        return Blob(len(b), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf
    crypt32, kernel32 = ctypes.windll.crypt32, ctypes.windll.kernel32
    kernel32.LocalFree.argtypes, kernel32.LocalFree.restype = [ctypes.c_void_p], ctypes.c_void_p
    src, keep1 = blob(data)
    ent, keep2 = blob(ENTROPY)
    out = Blob()
    fn = crypt32.CryptProtectData if encrypt else crypt32.CryptUnprotectData
    if not fn(ctypes.byref(src), None, ctypes.byref(ent), None, None, 1, ctypes.byref(out)):  # 1 = jamais de fenêtre
        raise OSError("chiffrement Windows impossible")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        kernel32.LocalFree(ctypes.cast(out.pbData, ctypes.c_void_p))


class Lamps:
    def __init__(self, path):
        self.path = path
        self.account_path = os.path.join(os.path.dirname(path), "tuya-compte.json")  # Access ID / Secret chiffrés
        self.lock = threading.Lock()
        self.slides, self.slide_lock = {}, threading.Lock()
        self.blinks = {}  # cible -> n° du clignotement en cours
        self.search_t = 0
        self.lamps = {}
        try:
            with open(path, encoding="utf-8") as f:
                d = json.load(f)
            self.lamps = {u: Lamp(u, i) for u, i in d.items() if hue.TARGET_RE.match("lsc:" + u) and i.get("key") and i.get("ip")}
        except (OSError, ValueError, AttributeError):
            pass

    def _save(self):
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({u: x.info for u, x in self.lamps.items()}, f, indent=2, ensure_ascii=False)
        os.replace(tmp, self.path)

    # ---- Compte Tuya mémorisé (chiffré par Windows, jamais envoyé au navigateur) ----
    def account(self):
        """(Access ID, Access Secret) mémorisés, None sinon."""
        try:
            with open(self.account_path, encoding="utf-8") as f:
                raw = bytes.fromhex(json.load(f)["data"])
            d = json.loads(_dpapi(raw, False).decode("utf-8"))
            return (d["id"], d["secret"]) if d.get("id") and d.get("secret") else None
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return None

    def remember(self, access, secret):
        data = _dpapi(json.dumps({"id": access, "secret": secret}).encode("utf-8"), True).hex()
        tmp = self.account_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"info": "Access ID et Access Secret Tuya, chiffrés par Windows (lisibles seulement sur ce PC, avec ce compte)",
                       "data": data}, f, indent=2, ensure_ascii=False)
        os.replace(tmp, self.account_path)

    def forget_account(self):
        try:
            os.remove(self.account_path)
        except FileNotFoundError:
            pass

    # ---- Ajout ----
    def pair(self, access, secret, keep=True):
        """Cherche les lampes du réseau et récupère leur clé. Sans codes : ceux mémorisés sur ce PC.
        keep = mémoriser les codes (chiffrés) s'ils ont marché."""
        saved = not access and not secret
        if saved:
            access, secret = self.account() or ("", "")
            if not access:
                raise TuyaError("colle l'Access ID et l'Access Secret")
        if not access or not secret:
            raise TuyaError("colle l'Access ID et l'Access Secret")
        found = [d for d in search() if d["version"] == "3.5" and hue.TARGET_RE.match("lsc:" + d["uuid"])]
        if not found:
            raise TuyaError("aucune lampe compatible trouvée. Vérifie qu'elle est allumée et sur le même réseau que ce PC "
                            "(les lampes plus anciennes, d'avant le protocole Tuya 3.5, ne sont pas encore gérées)")
        error, new = None, {}
        for region in CLOUD:
            try:
                cloud = Cloud(access, secret, region)
            except TuyaError as e:
                error = error or e
                continue
            for d in found:
                try:
                    name, key = cloud.local_key(d["id"])
                    new[d["uuid"]] = {"id": d["id"], "name": str(name)[:60], "key": key, "ip": hue.check_host(d["ip"])}
                except TuyaError as e:
                    error = error or e
            if new:
                break
        if not new:
            if saved:
                raise TuyaError(f"{error} (avec les codes mémorisés : s'ils ne marchent plus, l'essai IoT Core de Tuya a peut-être expiré ; "
                                "renouvelle-le gratuitement sur iot.tuya.com ou colle d'autres codes)")
            raise error
        if keep and not saved:
            try:
                self.remember(access, secret)
            except OSError as e:
                print(f"[lsc] codes Tuya non mémorisés : {e}")
        elif not keep and not saved:
            self.forget_account()
        with self.lock:
            for u, info in new.items():
                self._drop(u)
                self.lamps[u] = Lamp(u, info)
            self._save()
        return len(new)

    def check(self):
        """Appareils compatibles ou non, sans compte Tuya : marche aussi avec une lampe encore dans l'appli LSC."""
        found, old = scan(10)
        good = [d for d in found if d["version"] == "3.5"]
        return {"ok": [{"ip": d["ip"], "name": self.lamps[d["uuid"]].info["name"] if d["uuid"] in self.lamps else ""} for d in good],
                "old": old + [d["ip"] for d in found if d not in good]}

    def _drop(self, uid):
        old = self.lamps.pop(uid, None)
        if old:
            old.gone = True
            if old.lock.acquire(timeout=0.1):  # sinon la commande en cours la fermera en finissant
                old.close()
                old.lock.release()

    def forget(self):
        with self.lock:
            for u in list(self.lamps):
                self._drop(u)
            try:
                os.remove(self.path)
            except FileNotFoundError:
                pass

    def _find_again(self):
        """La box a peut-être donné une autre adresse à une lampe (au plus une recherche par minute)."""
        with self.lock:
            if time.time() - self.search_t < 60:
                return
            self.search_t = time.time()
        found, changed = {d["uuid"]: d for d in search(5)}, False
        with self.lock:
            for u, x in self.lamps.items():
                d = found.get(u)
                if d and d["ip"] != x.info["ip"]:
                    x.info = {**x.info, "ip": hue.check_host(d["ip"])}
                    x.retry_t, changed = 0, True
            if changed:
                self._save()

    # ---- Lecture ----
    def _of(self, target):
        """→ (lampes, partie ou None)"""
        uid, _, part = target[4:].partition("-")
        out = list(self.lamps.values()) if uid == "all" else [x for x in [self.lamps.get(uid)] if x]
        if not out:
            raise TuyaError("lampe LSC / Smart Life inconnue : ⚙️ › Lampes LSC / Smart Life")
        return out, part or None

    def _background(self, lamp):
        try:
            lamp.read()
        except TuyaError:
            try:
                self._find_again()
            except (TuyaError, OSError):
                pass
        finally:
            lamp.busy = False

    def _refresh(self, lamps):
        threads = []
        for x in lamps:
            with self.lock:
                now = time.time()
                if x.busy or now - x.t <= hue.STATE_TTL or now < x.retry_t:
                    continue
                x.busy = True
            threads.append(threading.Thread(target=self._background, args=(x,), daemon=True))
            threads[-1].start()
        return threads

    def state(self, targets):
        """Comme Hue.state : ne bloque jamais. → {cible: {"on", "bri"} ou None}"""
        items, used = {}, {}
        for t in targets:
            try:
                lamps, part = self._of(t)
                used.update({x.uid: x for x in lamps})
                lv = [v for v in (lamp_level(x.dps, part) for x in lamps if not x.error) if v]
            except TuyaError:
                items[t] = None
                continue
            lit = [v["bri"] for v in lv if v["on"]]
            items[t] = {"on": bool(lit), "bri": round(sum(lit) / len(lit)) if lit else 0} if lv else None
            colors = [v["color"] for v in sorted(lv, key=lambda v: not v["on"]) if "color" in v]
            if colors:  # présent seulement si la couleur se règle
                items[t]["color"] = colors[0]
            if len(lamps) == 1 and lv and "parts" in lv[0]:
                items[t]["parts"] = lv[0]["parts"]
        self._refresh(used.values())
        return items

    def inventory(self):
        """Pour ⚙️ et l'éditeur (jamais les clés)."""
        lamps = list(self.lamps.values())
        end = time.time() + 4
        for th in self._refresh(lamps):
            th.join(max(0, end - time.time()))
        out = []
        for x in sorted(lamps, key=lambda v: v.info["name"].lower()):
            one = {"id": "lsc:" + x.uid, "name": x.info["name"], "dim": "22" in x.dps or "24" in x.dps, "color": "24" in x.dps, "error": x.error}
            out.append(one)
            if has_parts(x.dps):
                out += [{**one, "id": f"{one['id']}-{p}", "name": f"{one['name']} – {p}", "part": p} for p in PARTS]
        return {"paired": bool(lamps), "lights": out, "account": os.path.exists(self.account_path) and self.account() is not None}

    # ---- Commandes ----
    def _each(self, lamps, make):
        """Même ordre à plusieurs lampes en parallèle ; signale la première erreur une fois toutes essayées."""
        errors = []

        def one(x):
            try:
                x.act(make)
            except TuyaError as e:
                errors.append(TuyaError(f"« {x.info['name']} » : {e}"))
        threads = [threading.Thread(target=one, args=(x,), daemon=True) for x in lamps[1:]]
        for th in threads:
            th.start()
        one(lamps[0])
        for th in threads:
            th.join()
        if errors:
            raise errors[0]

    def do(self, a):
        a = hue.clean(a)
        lamps, part = self._of(a["target"])
        if a["do"] == "toggle":
            stale = [x for x in lamps if time.time() - x.t > hue.STATE_TTL]
            for x in stale:
                try:
                    x.read()
                except TuyaError:
                    pass
            on = any((lamp_level(x.dps, part) or {}).get("on") for x in lamps if not x.error)
            a = {"do": "off" if on else "on"}
        if a["do"] == "blink":
            with self.lock:
                n = self.blinks[a["target"]] = self.blinks.get(a["target"], 0) + 1
            threading.Thread(target=self._blink, args=(lamps, part, a.get("secs") or 8, a["target"], n), daemon=True).start()
            return
        self.blinks.pop(a["target"], None)  # une autre commande arrête le clignotement en cours
        self._each(lamps, lambda dps: lamp_build(dps, a, part))

    def _blink(self, lamps, part=None, secs=8, target=None, n=None):
        """Clignote `secs` secondes (0,8 s allumée / éteinte) puis remet chaque lampe dans son état de départ."""
        steps = max(2, 2 * round(secs / 1.6))  # nombre pair : on finit sur l'état de départ

        def one(x):
            try:
                x.read()
                start = {k: v for k, v in x.dps.items() if k in ("20", "1", "101", "102") and isinstance(v, bool)}
                on = (lamp_level(x.dps, part) or {}).get("on")
                for i in range(steps):
                    if target and self.blinks.get(target) != n and i % 2 == 0:
                        return  # arrêté par une autre commande (on est sur l'état de départ)
                    x.act(lambda dps, a={"do": "on" if (i % 2 == 0) != bool(on) else "off"}: start if i % 2 else lamp_build(dps, a, part))
                    time.sleep(0.8)
            except TuyaError:
                pass
        for x in lamps:
            threading.Thread(target=one, args=(x,), daemon=True).start()

    def slide(self, target, pct):
        """Curseur : seule la position la plus récente est envoyée."""
        pct = max(0.0, min(100.0, float(pct)))
        with self.lock:
            n = self.slides[target] = self.slides.get(target, 0) + 1
        with self.slide_lock:
            if self.slides[target] != n:
                return
            a = {"do": "off"} if pct < 1 else {"do": "bri", "bri": round(pct)}
            lamps, part = self._of(target)
            self._each(lamps, lambda dps: lamp_build(dps, a, part))
            time.sleep(0.1)

    # ---- Séquences de couleurs (sequence.py) ----
    def seq_members(self, target=None):
        """Lampe entière, même pour une partie : tige et base partagent l'interrupteur général."""
        uid = target[4:].partition("-")[0] if target else "all"
        return {"lsc:" + u for u in self.lamps if uid in ("all", u)}

    def seq_ready(self, target):
        lamps, part = self._of(target)
        for x in lamps:
            if not x.dps:
                x.read()
            lamp_view(x.dps, part)
        if not any("24" in x.dps for x in lamps):
            raise TuyaError("cette lampe ne gère pas les couleurs")
        return self.seq_members(target)

    def seq_snap(self, target):
        snap = []
        for x in self._of(target)[0]:
            x.read()
            if "24" in x.dps:
                snap.append((x, {k: x.dps[k] for k in ("20", "101", "102", "21", "22", "23", "24", "105", "106") if x.dps.get(k) not in (None, "")}))
        return snap

    def seq_step(self, target, color, bri):
        lamps, part = self._of(target)
        a = {"do": "color", "color": color, "bri": bri}
        self._each([x for x in lamps if "24" in x.dps], lambda dps: lamp_build(dps, a, part))

    def seq_restore(self, snap):
        error = None
        for x, old in snap:
            look = {k: v for k, v in old.items() if not isinstance(v, bool)}
            if old.get("21") == "white":
                look.pop("24", None)  # l'envoyer repasserait la lampe en couleur
            try:
                for _ in range(3):  # la lampe ignore parfois un ordre : on relit pour être sûr
                    x.act(lambda dps: look)
                    time.sleep(0.2)
                    x.act(lambda dps: {k: v for k, v in old.items() if isinstance(v, bool)})
                    time.sleep(0.6)
                    x.read()
                    if all(x.dps.get(k) == old[k] for k in old if k in look or isinstance(old[k], bool)):
                        break
            except TuyaError as e:
                error = e
        if error:
            raise error
