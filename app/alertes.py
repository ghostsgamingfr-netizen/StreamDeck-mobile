"""Alertes à l'écran pour OBS : une page web (source navigateur, fond transparent) affiche un GIF, un texte, des
animations (confettis, cœurs…) et joue un son quand une réaction se déclenche (sub, bits, raid…) ou qu'on appuie sur un bouton.

- La page est servie par ce serveur : /alertes?k=CLÉ. La clé (data/alertes.json) ne permet QUE de voir les alertes :
  pas le code d'accès du Stream Deck, qui ne doit jamais apparaître dans OBS.
- La page demande les nouvelles alertes toutes les 0,7 s (/alertes/poll) et les joue l'une après l'autre.
- Les GIF / images / vidéos de la personne sont dans data/alertes/. Les sons sont ceux du soundboard.
- Action : {"type":"alert", gif, fx, text, ms, pos, anim, size, tcolor, hl, sound, volume}.
- Action {"type":"alert_replay"} : rejoue la dernière alerte (si OBS l'a ratée), avec le même pseudo.
"""
import json
import os
import re
import secrets
import threading
import time

SOURCE = "Alertes (Stream Deck)"
MIME = {".gif": "image/gif", ".png": "image/png", ".webp": "image/webp", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
        ".mp4": "video/mp4", ".webm": "video/webm"}
MAX_FILE = 20 * 1024 * 1024
MAX_TOTAL = 300 * 1024 * 1024
KEEP = 30                     # alertes gardées pour la page (elle ne lit que les nouvelles)
FX = ("none", "confettis", "coeurs", "etoiles", "diamants", "fusees", "feu", "pluie")
ANIM = ("zoom", "slide", "fade", "bounce")
POS = ("top", "center", "bottom")
HEX = re.compile(r"^#[0-9a-fA-F]{6}$")
NAME_RE = re.compile(r"^[\w\-()'&!+, .]{1,70}\.(gif|png|webp|jpe?g|mp4|webm)$", re.I | re.U)
URL_RE = re.compile(r"^https?://[^\s\"'<>]{3,500}$", re.I)
DEFAULT = {"gif": "", "fx": "confettis", "text": "", "ms": 6000, "pos": "center", "anim": "zoom", "size": 40,
           "tcolor": "#ffffff", "hl": "#a970ff", "sound": "", "volume": 80}


def valid_name(name):
    name = str(name or "")
    return bool(NAME_RE.match(name)) and not name.startswith(".") and name == os.path.basename(name)


def clean_name(name):
    base, ext = os.path.splitext(os.path.basename(str(name or "").replace("\\", "/")))
    if ext.lower() not in MIME:
        raise ValueError("format non géré : GIF, PNG, WEBP, JPG, MP4 ou WEBM")
    base = re.sub(r"[^\w\-()'&!+, .]", " ", base, flags=re.U)
    base = re.sub(r"\s+", " ", base).strip(" .")[:60].strip(" .") or "alerte"
    return base + ext.lower()


def looks_like(data, name):
    ext = os.path.splitext(name)[1].lower()
    if ext == ".gif":
        return data[:6] in (b"GIF87a", b"GIF89a")
    if ext == ".png":
        return data[:8] == b"\x89PNG\r\n\x1a\n"
    if ext == ".webp":
        return data[:4] == b"RIFF" and data[8:12] == b"WEBP"
    if ext in (".jpg", ".jpeg"):
        return data[:3] == b"\xff\xd8\xff"
    if ext == ".mp4":
        return data[4:8] == b"ftyp"
    if ext == ".webm":
        return data[:4] == b"\x1a\x45\xdf\xa3"
    return False


def _int(v, lo, hi, default):
    try:
        return max(lo, min(hi, int(float(v))))
    except (TypeError, ValueError, OverflowError):
        return default


def view(a):
    """Action telle que l'éditeur l'affiche (valeurs par défaut comprises)."""
    out = dict(DEFAULT)
    out.update({k: a[k] for k in DEFAULT if k in a and a[k] is not None})
    out["type"] = "alert"
    return out


class Alerts:
    def __init__(self, folder, key_path):
        self.folder, self.key_path = folder, key_path
        self.lock = threading.Lock()
        self.items = []          # [{id, ...action}]
        self.last = 0
        self.seen = 0            # dernière visite de la page par OBS (pas l'aperçu de ⚙️)
        self._key = None

    # ---- Clé de la page ----
    def key(self):
        if self._key:
            return self._key
        try:
            with open(self.key_path, encoding="utf-8") as f:
                k = json.load(f).get("key")
            if isinstance(k, str) and len(k) >= 16:
                self._key = k
                return k
        except (OSError, ValueError, AttributeError):
            pass
        return self.new_key()

    def new_key(self):
        """Nouvelle adresse : l'ancienne ne marche plus (si elle a été montrée par erreur à l'écran)."""
        self._key = secrets.token_urlsafe(18)
        os.makedirs(os.path.dirname(self.key_path), exist_ok=True)
        tmp = self.key_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"key": self._key}, f)
        os.replace(tmp, self.key_path)
        return self._key

    def check(self, k):
        return isinstance(k, str) and secrets.compare_digest(k.encode(), self.key().encode())

    # ---- File des alertes ----
    def push(self, action):
        with self.lock:
            self.last += 1
            self.items.append({**view(action), "id": self.last, "who": action.get("who"), "n": action.get("n"),
                               "months": action.get("months"), "said": str(action.get("said") or "")[:300]})
            del self.items[:-KEEP]
            return self.last

    def replay(self):
        """Rejoue la dernière alerte (nouveau numéro : la page d'OBS la joue même si elle l'a déjà vue)."""
        with self.lock:
            if not self.items:
                raise ValueError("aucune alerte à rejouer depuis le lancement du Stream Deck")
            self.last += 1
            self.items.append({**self.items[-1], "id": self.last})
            del self.items[:-KEEP]
            return self.last

    def since(self, n, from_obs=True):
        """Alertes après le numéro n. n < 0 = première visite : on ne rejoue pas les anciennes."""
        if from_obs:
            self.seen = time.time()
        with self.lock:
            return {"last": self.last, "items": [] if n < 0 else [x for x in self.items if x["id"] > n]}

    def connected(self):
        return time.time() - self.seen < 6

    # ---- Fichiers (data/alertes) ----
    def list(self):
        try:
            return sorted((n for n in os.listdir(self.folder) if valid_name(n)), key=str.lower)
        except OSError:
            return []

    def files(self):
        return [{"name": n, "size": os.path.getsize(os.path.join(self.folder, n))} for n in self.list()]

    def path(self, name):
        if valid_name(name) and os.path.isfile(os.path.join(self.folder, name)):
            return os.path.join(self.folder, name)
        raise ValueError(f"image introuvable : {name}")

    def add(self, name, data):
        name = clean_name(name)
        if not valid_name(name):
            raise ValueError("nom de fichier invalide")
        if not data or len(data) > MAX_FILE:
            raise ValueError("fichier vide ou trop gros (20 Mo maximum)")
        if not looks_like(data, name):
            raise ValueError("ce fichier n'est pas une vraie image ou vidéo de ce format")
        os.makedirs(self.folder, exist_ok=True)
        if sum(x["size"] for x in self.files()) + len(data) > MAX_TOTAL:
            raise ValueError("il y a déjà trop de fichiers : supprimes-en (300 Mo maximum)")
        base, ext = os.path.splitext(name)
        n = 2
        while os.path.exists(os.path.join(self.folder, name)):  # ne remplace jamais un fichier existant
            name = f"{base} ({n}){ext}"
            n += 1
        tmp = os.path.join(self.folder, name + ".tmp")
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, os.path.join(self.folder, name))
        return name

    def delete(self, name):
        os.remove(self.path(name))

    def clean(self, a, sound_path):
        """Vérifie une action d'alerte (éditeur, ▶ Essayer, réactions). sound_path(nom) lève ValueError si le son n'existe pas."""
        gif = str(a.get("gif") or "").strip()
        if gif and not URL_RE.match(gif):
            self.path(gif)
        text = re.sub(r"\s+", " ", str(a.get("text") or "")).strip()[:200]
        fx = a.get("fx") if a.get("fx") in FX else DEFAULT["fx"]
        if not gif and not text and fx == "none":
            raise ValueError("choisis un GIF, une animation ou un texte pour l'alerte")
        sound = str(a.get("sound") or "")
        if sound:
            sound_path(sound)
        out = {"type": "alert", "gif": gif, "fx": fx, "text": text,
               "ms": _int(a.get("ms"), 2000, 30000, DEFAULT["ms"]),
               "pos": a.get("pos") if a.get("pos") in POS else DEFAULT["pos"],
               "anim": a.get("anim") if a.get("anim") in ANIM else DEFAULT["anim"],
               "size": _int(a.get("size"), 10, 100, DEFAULT["size"]),
               "tcolor": a["tcolor"] if HEX.match(str(a.get("tcolor") or "")) else DEFAULT["tcolor"],
               "hl": a["hl"] if HEX.match(str(a.get("hl") or "")) else DEFAULT["hl"],
               "sound": sound, "volume": _int(a.get("volume"), 1, 100, DEFAULT["volume"])}
        return out


class ObsAlerts:
    """La source navigateur dans OBS : créée une fois, mise dans chaque scène « racine » (pas dans celles incluses
    dans une autre, sinon l'alerte s'afficherait deux fois)."""

    def __init__(self, request):
        self.request = request

    def installed(self):
        return any(i.get("inputName") == SOURCE for i in self.request("GetInputList").get("inputs", []))

    def _items(self, scene):
        mine, nested = [], set()
        for it in self.request("GetSceneItemList", {"sceneName": scene}).get("sceneItems", []):
            if it.get("sourceName") == SOURCE:
                mine.append(it.get("sceneItemId"))
            if it.get("isGroup"):
                for g in self.request("GetGroupSceneItemList", {"sceneName": it["sourceName"]}).get("sceneItems", []):
                    if g.get("sourceType") == "OBS_SOURCE_TYPE_SCENE":
                        nested.add(g.get("sourceName"))
            elif it.get("sourceType") == "OBS_SOURCE_TYPE_SCENE":
                nested.add(it.get("sourceName"))
        return mine, nested

    def _size(self):
        try:
            v = self.request("GetVideoSettings")
            return int(v.get("baseWidth") or 1920), int(v.get("baseHeight") or 1080)
        except Exception:
            return 1920, 1080

    def install(self, url):
        w, h = self._size()
        settings = {"url": url, "width": w, "height": h, "reroute_audio": True, "shutdown": False,
                    "restart_when_active": False, "css": ""}
        scenes = [s["sceneName"] for s in self.request("GetSceneList").get("scenes", [])]
        items = {s: self._items(s) for s in scenes}
        nested = set().union(*(x[1] for x in items.values())) if items else set()
        roots = [s for s in scenes if s not in nested]
        if not roots:
            raise ValueError("aucune scène trouvée dans OBS")
        if not self.installed():
            self.request("CreateInput", {"sceneName": roots[0], "inputName": SOURCE, "inputKind": "browser_source",
                                         "inputSettings": settings, "sceneItemEnabled": True})
            items[roots[0]][0].append(None)
        else:  # adresse ou taille changée (nouvelle clé, autre IP)
            self.request("SetInputSettings", {"inputName": SOURCE, "inputSettings": settings, "overlay": True})
        for s in scenes:
            mine = items[s][0]
            if s in roots and not mine:
                self.request("CreateSceneItem", {"sceneName": s, "sourceName": SOURCE, "sceneItemEnabled": True})
            elif s not in roots:
                for i in mine:
                    self.request("RemoveSceneItem", {"sceneName": s, "sceneItemId": i})
        return len(roots)

    def update_url(self, url):
        if self.installed():
            self.request("SetInputSettings", {"inputName": SOURCE, "inputSettings": {"url": url}, "overlay": True})

    def uninstall(self):
        if self.installed():
            self.request("RemoveInput", {"inputName": SOURCE})
