"""
Lampes Philips Hue : recherche du pont, association (bouton rond du pont) et pilotage en local (API v1 du pont).
Tout passe par le réseau de la maison ; la clé donnée par le pont est dans data/hue.json et n'est jamais envoyée
au navigateur. Bibliothèque standard uniquement.

Une cible s'écrit "light:3" (une lampe), "group:1" (une pièce ou une zone) ou "group:0" (toutes les lampes).
"""
import http.client
import ipaddress
import json
import os
import re
import socket
import threading
import time

DO = ("toggle", "on", "off", "bri", "color", "white", "scene", "blink", "loop", "seq")
BLINK_SECS = 15  # durée du clignotement du pont Hue (« lselect ») quand rien n'est choisi
TARGET_RE = re.compile(r"^((light|group):\d{1,6}|lsc:[A-Za-z0-9]{3,40}(-tige|-base)?)$")  # lsc: = lampes Tuya (tuya.py)
SCENE_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
HOST_RE = re.compile(r"^(\d{1,3}(?:\.\d{1,3}){3})(?::(\d{1,5}))?$")
WHITES = {"chaud": 400, "neutre": 290, "froid": 180}  # en mireds (153 = très froid, 500 = très chaud)
STATE_TTL = 2.5   # s entre deux lectures de l'état des lampes
INV_TTL = 300     # s entre deux lectures des pièces et des scènes


class HueError(Exception):
    pass


def check_host(host):
    """Uniquement une adresse IPv4 du réseau local (le serveur ne doit pas pouvoir être envoyé ailleurs)."""
    host = str(host or "").strip()
    m = HOST_RE.match(host)
    try:
        if not m or not ipaddress.ip_address(m.group(1)).is_private or not 0 < int(m.group(2) or 1) < 65536:
            raise ValueError
    except ValueError:
        raise HueError("adresse du pont invalide : il faut une adresse IP du réseau local (ex. 192.168.1.30)")
    return host


def hex_to_xy(color):
    """Couleur #rrggbb → coordonnées xy du pont (formule de Philips, espace sRGB)."""
    rgb = [int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    r, g, b = [((c + 0.055) / 1.055) ** 2.4 if c > 0.04045 else c / 12.92 for c in rgb]
    x = r * 0.4124 + g * 0.3576 + b * 0.1805
    y = r * 0.2126 + g * 0.7152 + b * 0.0722
    z = r * 0.0193 + g * 0.1192 + b * 0.9505
    s = x + y + z
    return [0.3127, 0.3290] if s <= 0 else [round(x / s, 4), round(y / s, 4)]


def xy_to_hex(xy):
    """Inverse de hex_to_xy, à pleine luminosité (pour placer le repère sur la roue des couleurs)."""
    x, y = float(xy[0]), max(float(xy[1]), 0.0001)
    X, Z = x / y, (1 - x - y) / y
    rgb = [max(0.0, c) for c in (X * 3.2406 - 1.5372 - Z * 0.4986, -X * 0.9689 + 1.8758 + Z * 0.0415, X * 0.0557 - 0.2040 + Z * 1.0570)]
    top = max(rgb) or 1
    return "#" + "".join(f"{round(255 * (12.92 * c if c <= 0.0031308 else 1.055 * c ** (1 / 2.4) - 0.055)):02x}" for c in (v / top for v in rgb))


def to_bri(pct):
    return max(1, min(254, round(float(pct) * 2.54)))


def _http(scheme, host, method, path, body=None, timeout=4):
    if scheme == "https":
        import ssl
        ctx = ssl.create_default_context()  # le pont a un certificat Signify, inconnu de Windows
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        conn = http.client.HTTPSConnection(host, timeout=timeout, context=ctx)
    else:
        conn = http.client.HTTPConnection(host, timeout=timeout)
    try:
        conn.request(method, path, None if body is None else json.dumps(body), {"Content-Type": "application/json"})
        return json.loads(conn.getresponse().read().decode("utf-8"))
    except (OSError, ImportError, http.client.HTTPException, ValueError) as e:
        raise HueError("pont Hue injoignable : vérifie qu'il est branché et son adresse IP") from e
    finally:
        conn.close()


def probe(host):
    """Vérifie qu'il y a bien un pont Hue à cette adresse → {host, scheme, id, name}, sinon HueError."""
    for scheme in ("https", "http"):
        try:
            d = _http(scheme, host, "GET", "/api/0/config", timeout=3)
        except HueError:
            continue
        if isinstance(d, dict) and d.get("bridgeid"):
            return {"host": host, "scheme": scheme, "id": str(d["bridgeid"]), "name": str(d.get("name") or "Pont Hue")[:60]}
    raise HueError(f"pas de pont Hue trouvé à l'adresse {host}")


def _mdns(local_ip, wait=2.0):
    """Question mDNS « _hue._tcp.local » sur le réseau local → adresses IP qui répondent."""
    query = b"\0\0\0\0\0\1\0\0\0\0\0\0\x04_hue\x04_tcp\x05local\0\0\x0c\x80\x01"  # PTR, réponse directe demandée
    found = []
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(local_ip))
        s.sendto(query, ("224.0.0.251", 5353))
        end = time.time() + wait
        while time.time() < end:
            s.settimeout(max(0.05, end - time.time()))
            data, addr = s.recvfrom(9000)
            if b"_hue" in data and addr[0] not in found:
                found.append(addr[0])
    except OSError:  # délai écoulé, ou multicast bloqué
        pass
    finally:
        s.close()
    return found


def _cloud():
    """Plan B : le service de découverte de Philips donne les ponts vus depuis la même box."""
    try:
        d = _http("https", "discovery.meethue.com", "GET", "/", timeout=5)
        return [str(b["internalipaddress"]) for b in d if isinstance(b, dict) and b.get("internalipaddress")]
    except (HueError, TypeError):
        return []


def search(local_ip):
    out = []
    for source in (lambda: _mdns(local_ip), _cloud):
        for ip in source()[:8]:
            try:
                out.append(probe(check_host(ip)))
            except HueError:
                pass
        if out:
            break
    return out


class Hue:
    def __init__(self, path, local_ip):
        self.path = path
        self.local_ip = local_ip
        self.lock = threading.Lock()
        self.slide_lock = threading.Lock()
        self.slides = {}         # cible -> n° du dernier mouvement de curseur
        self.slide_t = 0
        self.gen = 0             # change à chaque commande : une lecture commencée avant est ignorée
        self.blinks = {}         # cible -> n° du clignotement en cours (durée choisie)
        self.busy = False
        self.moved_t = 0
        self._reset()
        try:
            with open(path, encoding="utf-8") as f:
                d = json.load(f)
            self.data = d if isinstance(d, dict) and d.get("key") and d.get("host") else None
        except (OSError, ValueError):
            self.data = None

    def _reset(self):
        self.lights, self.groups, self.scenes = {}, {}, {}
        self.t = self.inv_t = 0
        self.error = None

    def _save(self):
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.data, f, indent=2, ensure_ascii=False)
        os.replace(tmp, self.path)

    # ---- Association ----
    def pair(self, host):
        """Un essai d'association. None tant que le bouton du pont n'a pas été pressé."""
        info = probe(check_host(host))
        res = _http(info["scheme"], info["host"], "POST", "/api", {"devicetype": "stream_deck_mobile#pc"})
        first = res[0] if isinstance(res, list) and res and isinstance(res[0], dict) else {}
        if (first.get("error") or {}).get("type") == 101:
            return None
        key = (first.get("success") or {}).get("username")
        if not key:
            raise HueError("le pont a refusé l'association")
        self.gen += 1
        self.data = {**info, "key": str(key)}
        self._reset()
        self._save()
        return True

    def forget(self):
        self.gen += 1
        self.data = None
        self._reset()
        try:
            os.remove(self.path)
        except FileNotFoundError:
            pass

    # ---- Échanges avec le pont ----
    def _call(self, method, path, body=None):
        d = self.data
        if not d:
            raise HueError("lampes Hue non associées : ⚙️ › Lampes Philips Hue")
        res = _http(d.get("scheme", "https"), d["host"], method, f"/api/{d['key']}{path}", body)
        for item in res if isinstance(res, list) else []:
            err = item.get("error") if isinstance(item, dict) else None
            if err:
                raise HueError({1: "le pont Hue ne reconnaît plus le Stream Deck : refais l'association dans ⚙️",
                                3: "lampe, pièce ou scène introuvable sur le pont Hue",
                                6: "cette lampe ne gère pas ce réglage (couleur ou luminosité)",
                                7: "réglage refusé par le pont Hue",
                                }.get(err.get("type"), f"pont Hue : {err.get('description', 'erreur')}"))
        return res

    def load(self, inventory=False):
        """Lit l'état des lampes (et, de temps en temps, les pièces et les scènes)."""
        gen = self.gen
        try:
            lights = self._call("GET", "/lights")
            inv = None
            if inventory or time.time() - self.inv_t > INV_TTL:
                inv = self._call("GET", "/groups"), self._call("GET", "/scenes")
        except HueError as e:
            if gen == self.gen:
                self.error, self.t = str(e), time.time()
            raise
        with self.lock:
            if inv and self.data:
                self.groups, self.scenes = inv
                self.inv_t = time.time()
            if gen == self.gen:
                self.lights, self.t = lights, time.time()
                self.error = None

    def _find_again(self):
        """La box a peut-être donné une nouvelle adresse au pont : on le cherche (au plus une fois par minute)."""
        if not self.data or time.time() - self.moved_t < 60:
            return
        self.moved_t = time.time()
        data = self.data
        for ip in _mdns(self.local_ip()):
            try:
                info = probe(check_host(ip))
            except HueError:
                continue
            if info["id"] == data.get("id") and info["host"] != data["host"] and self.data is data:
                self.data = {**data, "host": info["host"], "scheme": info["scheme"]}
                self._save()
                self.t = 0
                return

    def _background(self):
        try:
            self.load()
        except HueError:
            try:
                self._find_again()
            except OSError:
                pass
        finally:
            self.busy = False

    # ---- Lecture ----
    def members(self, target):
        kind, tid = target.split(":")
        if kind == "light":
            return [tid]
        if tid == "0":
            return list(self.lights)
        return [str(x) for x in (self.groups.get(tid) or {}).get("lights") or []]

    def level(self, target):
        """{"on", "bri" en %} d'une lampe ou d'un groupe (moyenne des lampes allumées), None si introuvable."""
        sts = [self.lights[i].get("state") or {} for i in self.members(target) if i in self.lights]
        if not sts:
            return None
        lit = [s for s in sts if s.get("on") and s.get("reachable", True)]
        out = {"on": bool(lit), "bri": round(sum(s.get("bri", 254) for s in lit) / len(lit) / 2.54) if lit else 0}
        tinted = [s for s in lit or sts if "xy" in s] or [s for s in sts if "xy" in s]
        if tinted:  # présent seulement si la couleur se règle ; "" = blanc
            try:
                out["color"] = "" if tinted[0].get("colormode") == "ct" else xy_to_hex(tinted[0]["xy"])
            except (TypeError, ValueError, IndexError):
                out["color"] = ""
        return out

    def state(self, targets):
        """État pour le téléphone. Ne bloque jamais : la lecture se fait en arrière-plan."""
        if not self.data:
            return {"error": "lampes Hue non associées", "items": {}}
        with self.lock:
            start = not self.busy and time.time() - self.t > STATE_TTL
            self.busy = self.busy or start
            items = {t: None if self.error else self.level(t) for t in targets}
        if start:
            threading.Thread(target=self._background, daemon=True).start()
        return {"error": self.error, "items": items}

    def inventory(self):
        """Lampes, pièces et scènes pour l'éditeur de boutons et ⚙️ (jamais la clé)."""
        if not self.data:
            return {"paired": False}
        out = {"paired": True, "name": self.data.get("name"), "host": self.data["host"],
               "error": None, "lights": [], "groups": [], "scenes": []}
        try:
            self.load(inventory=True)
        except HueError as e:
            out["error"] = str(e)
            return out
        by_name = lambda lst: sorted(lst, key=lambda x: x["name"].lower())
        out["lights"] = by_name([{"id": "light:" + i, "name": str(v.get("name") or i), "dim": "bri" in (v.get("state") or {}),
                                  "color": "xy" in (v.get("state") or {})} for i, v in self.lights.items()])
        out["groups"] = [{"id": "group:0", "name": "Toutes les lampes"}] + by_name(
            [{"id": "group:" + i, "name": str(g.get("name") or i)} for i, g in self.groups.items()
             if g.get("lights") and g.get("type") != "Entertainment"])
        room = lambda s: str((self.groups.get(str(s.get("group"))) or {}).get("name") or "Autres")
        out["scenes"] = sorted([{"id": i, "name": str(s.get("name") or i), "room": room(s)}
                                for i, s in self.scenes.items() if not s.get("recycle")],
                               key=lambda s: (s["room"].lower(), s["name"].lower()))
        return out

    # ---- Commandes ----
    def _put(self, target, body):
        kind, tid = target.split(":")
        self._call("PUT", f"/lights/{tid}/state" if kind == "light" else f"/groups/{tid}/action", body)
        # Affichage immédiat, sans attendre la prochaine lecture du pont
        with self.lock:
            self.gen += 1
            for i in self.members(target):
                st = (self.lights.get(i) or {}).get("state")
                if st is not None:
                    st.update({k: v for k, v in body.items() if k in ("on", "effect") or k in ("bri", "xy") and k in st})
                    if "xy" in body or "ct" in body:
                        st["colormode"] = "xy" if "xy" in body else "ct"
            self.t = time.time()

    def _fresh(self):
        if time.time() - self.t > STATE_TTL or self.error or not self.lights:
            self.load()

    def do(self, a):
        a = clean(a)
        do = a["do"]
        if do == "scene":
            if a["scene"] not in self.scenes:
                self.load(inventory=True)
            scene = self.scenes.get(a["scene"])
            if not scene:
                raise HueError("scène introuvable sur le pont Hue (supprimée dans l'appli Hue ?)")
            self._put("group:" + str(scene.get("group") or 0), {"scene": a["scene"]})
            self.t = 0  # la scène décide de l'état de chaque lampe : on relit tout de suite
            return
        target = a["target"]
        if do != "blink" and self.blinks.pop(target, None) is not None:
            self._put(target, {"alert": "none"})  # une autre commande arrête le clignotement en cours
        if do in ("toggle", "loop"):
            self._fresh()
        if do == "toggle":
            body = {"on": not (self.level(target) or {}).get("on")}
        elif do == "off":
            body = {"on": False}
        elif do == "blink":
            secs = a.get("secs") or BLINK_SECS
            with self.lock:
                n = self.blinks[target] = self.blinks.get(target, 0) + 1
            self._put(target, {"alert": "lselect" if secs > 1 else "select"})
            if secs > 1 and secs != BLINK_SECS:
                threading.Thread(target=self._blink_until, args=(target, n, secs), daemon=True).start()
            return
        elif do == "loop":
            running = any((self.lights.get(i) or {}).get("state", {}).get("effect") == "colorloop" for i in self.members(target))
            body = {"effect": "none"} if running else {"on": True, "effect": "colorloop"}
        else:
            body = {"on": True}
            if do == "color":
                body["xy"] = hex_to_xy(a["color"])
            if do == "white":
                body["ct"] = WHITES[a["white"]]
            if a.get("bri"):
                body["bri"] = to_bri(a["bri"])
            if do in ("color", "white"):  # arrête un arc-en-ciel en cours, sinon il continue par-dessus
                self._fresh()
                if any((self.lights.get(i) or {}).get("state", {}).get("effect") == "colorloop" for i in self.members(target)):
                    self._put(target, {"effect": "none"})
        self._put(target, body)

    def _blink_until(self, target, n, secs):
        """Le pont fait clignoter 15 s : on arrête plus tôt, ou on relance toutes les 14 s pour durer plus longtemps."""
        start = last = time.time()
        while True:
            left = secs - (time.time() - start)
            time.sleep(max(0.05, min(left, 14 - (time.time() - last))))
            if self.blinks.get(target) != n:
                return  # autre commande ou nouveau clignotement
            if time.time() - start >= secs - 0.05:
                break
            if time.time() - last >= 13.9:
                self._put(target, {"alert": "lselect"})
                last = time.time()
        if self.blinks.get(target) == n:
            self.blinks.pop(target, None)
            try:
                self._put(target, {"alert": "none"})
            except HueError:
                pass

    def slide(self, target, pct):
        """Curseur de luminosité. Le pont accepte ~10 ordres/s pour une lampe et bien moins pour un groupe :
        on n'envoie que la position la plus récente."""
        pct = max(0.0, min(100.0, float(pct)))
        with self.lock:
            n = self.slides[target] = self.slides.get(target, 0) + 1
        with self.slide_lock:
            pause = (0.1 if target.startswith("light") else 0.4) - (time.time() - self.slide_t)
            if self.slides[target] == n and pause > 0:
                time.sleep(pause)
            if self.slides[target] != n:
                return  # une position plus récente attend déjà
            self.slide_t = time.time()
            self._put(target, {"on": False} if pct < 1 else {"on": True, "bri": to_bri(pct), "transitiontime": 2})


    # ---- Séquences de couleurs (sequence.py) ----
    def seq_members(self, target=None):
        return {"light:" + i for i in (self.members(target) if target else self.lights)}

    def seq_ready(self, target):
        self._fresh()
        lv = self.level(target)
        if not lv:
            raise HueError("lampe ou pièce introuvable sur le pont Hue")
        if "color" not in lv:
            raise HueError("cette lampe ne gère pas les couleurs")
        return self.seq_members(target)

    def seq_snap(self, target):
        self.load()
        snap = {i: dict(self.lights[i]["state"]) for i in self.members(target) if (self.lights.get(i) or {}).get("state")}
        if any(s.get("effect") == "colorloop" for s in snap.values()):
            self._put(target, {"effect": "none"})
        return snap

    def seq_step(self, target, color, bri):
        self._put(target, {"on": True, "xy": hex_to_xy(color), "bri": to_bri(bri), "transitiontime": 2})

    def seq_restore(self, snap):
        error = None
        for i, s in snap.items():
            if not s.get("reachable", True):
                continue
            body = {"on": True, **({"bri": s["bri"]} if "bri" in s else {})}
            if "ct" in s and s.get("colormode") == "ct":
                body["ct"] = s["ct"]
            elif "xy" in s:
                body["xy"] = s["xy"]
            try:
                self._put("light:" + i, body)  # le pont refuse une couleur sur une lampe éteinte : on l'éteint après
                if not s.get("on"):
                    time.sleep(0.1)
                    self._put("light:" + i, {"on": False})
                elif s.get("effect") == "colorloop":
                    self._put("light:" + i, {"effect": "colorloop"})
            except HueError as e:
                error = e
            time.sleep(0.1)
        if error:
            raise error


def clean_target(v):
    v = str(v or "").strip()
    if not TARGET_RE.match(v):
        raise ValueError("choisis une lampe ou une pièce")
    return v


def clean(a):
    """Vérifie une action de bouton et ne garde que les champs connus."""
    do = a.get("do")
    if do not in DO:
        raise ValueError(f"action Hue inconnue : {do}")
    out = {"type": "hue", "do": do}
    if do == "scene":
        out["scene"] = str(a.get("scene") or "")
        if not SCENE_RE.match(out["scene"]):
            raise ValueError("choisis une scène Hue")
        return out
    out["target"] = clean_target(a.get("target"))
    if do == "loop" and out["target"].startswith("lsc:"):
        raise ValueError("l'arc-en-ciel marche uniquement avec les lampes Hue")
    if do == "color":
        out["color"] = str(a.get("color") or "")
        if not COLOR_RE.match(out["color"]):
            raise ValueError("couleur de lampe invalide")
    if do == "seq":  # suite de couleurs, puis retour à l'état de départ
        cols = a.get("colors")
        if not isinstance(cols, list) or not 1 <= len(cols) <= 8 or not all(COLOR_RE.match(str(c)) for c in cols):
            raise ValueError("choisis entre 1 et 8 couleurs")
        out["colors"] = [str(c) for c in cols]
        for k, default, low, high, what in (("ms", 500, 300, 5000, "le temps par couleur doit être entre 0,3 et 5 secondes"),
                                            ("secs", 8, 1, 60, "la séquence doit durer entre 1 et 60 secondes"),
                                            ("bri", 100, 1, 100, "la luminosité doit être entre 1 et 100 %")):
            try:
                out[k] = int(float(a.get(k) or default))
            except (TypeError, ValueError, OverflowError):
                out[k] = 0
            if not low <= out[k] <= high:
                raise ValueError(what)
    if do == "blink" and a.get("secs") not in (None, ""):  # durée choisie (sinon : 15 s Hue, 8 s LSC, comme avant)
        try:
            out["secs"] = int(float(a.get("secs")))
        except (TypeError, ValueError, OverflowError):
            out["secs"] = 0
        if not 1 <= out["secs"] <= 60:
            raise ValueError("le clignotement doit durer entre 1 et 60 secondes")
    if do == "white":
        out["white"] = a.get("white") or "chaud"
        if out["white"] not in WHITES:
            raise ValueError("blanc inconnu (chaud, neutre ou froid)")
    if do == "bri" or (do in ("color", "white") and a.get("bri")):
        try:
            out["bri"] = int(float(a.get("bri")))
            if not 1 <= out["bri"] <= 100:
                raise ValueError
        except (TypeError, ValueError):
            raise ValueError("la luminosité doit être entre 1 et 100 %")
    return out
