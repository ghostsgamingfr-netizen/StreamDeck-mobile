"""
Soundboard : sons MP3 / WAV rangés dans data/sons/ et joués par le PC du serveur (Windows, API MCI de winmm, en ctypes).
MCI exige que tous les ordres viennent du même fil d'exécution : un seul fil s'occupe de tous les sons.
"""
import os
import queue
import re
import threading

EXT = (".mp3", ".wav")
MAX_FILE = 20 * 1024 * 1024
MAX_TOTAL = 300 * 1024 * 1024
MAX_PLAYING = 8
BASE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sons")  # sons inclus (créés par dev/sons_inclus.py)
LOOK = {  # icône et couleur des boutons créés pour les sons inclus
    "Applaudissements": ("👏", "#30a46c"), "Ba dum tss": ("🥁", "#f76b15"), "Roulement de tambour": ("🥁", "#8e4ec6"),
    "Fanfare": ("🎉", "#ffc53d"), "Trombone triste": ("🎺", "#3e63dd"), "Corne de stade": ("📯", "#e5484d"),
    "Suspense": ("😱", "#8e4ec6"), "Criquets": ("🦗", "#30a46c"), "Ding": ("✅", "#30a46c"), "Buzzer": ("❌", "#e5484d"),
    "Piece": ("🪙", "#ffc53d"), "Level up": ("⬆️", "#0090ff"), "Game over": ("💀", "#3a3f4b"), "Alerte": ("🚨", "#e5484d"),
    "Boing": ("🤪", "#d6409f"), "Laser": ("🔫", "#12a594"), "Explosion": ("💥", "#f76b15"), "Gong": ("🔔", "#ffc53d"),
    "Whoosh": ("💨", "#12a594"), "Scratch": ("💿", "#3e63dd"), "Battement de coeur": ("💓", "#d6409f")}
SHORT = {"Applaudissements": "Bravo", "Piece": "Pièce", "Roulement de tambour": "Roulement", "Battement de coeur": "Cœur"}  # noms des boutons
NAME_RE = re.compile(r"^[\w\-()'&!+, .]{1,70}\.(mp3|wav)$", re.I | re.U)


def valid_name(name):
    name = str(name or "")
    return bool(NAME_RE.match(name)) and not name.startswith(".") and name == os.path.basename(name)


def clean_name(name):
    """Nom de fichier sûr à partir de celui envoyé par le navigateur."""
    base, ext = os.path.splitext(os.path.basename(str(name or "").replace("\\", "/")))
    if ext.lower() not in EXT:
        raise ValueError("format non géré : choisis un fichier MP3 ou WAV")
    base = re.sub(r"[^\w\-()'&!+, .]", " ", base, flags=re.U)
    base = re.sub(r"\s+", " ", base).strip(" .")[:60].strip(" .") or "son"
    return base + ext.lower()


def looks_like_audio(data, name):
    if name.lower().endswith(".wav"):
        return data[:4] == b"RIFF" and data[8:12] == b"WAVE"
    return data[:3] == b"ID3" or (len(data) > 2 and data[0] == 0xFF and data[1] & 0xE0 == 0xE0)


def clean(a, folder):
    """Vérifie une action de bouton."""
    if a.get("do") == "stop":
        return {"type": "sound", "do": "stop"}
    name = str(a.get("file") or "")
    if not valid_name(name) or not any(os.path.isfile(os.path.join(d, name)) for d in (folder, BASE)):
        raise ValueError("choisis un son (ou ajoute-le d'abord)")
    try:
        vol = int(float(a.get("volume") if a.get("volume") not in (None, "") else 100))
    except (TypeError, ValueError, OverflowError):
        vol = 100
    return {"type": "sound", "do": "play", "file": name, "volume": max(1, min(100, vol))}


class Sounds:
    def __init__(self, folder):
        self.folder = folder
        self.q = queue.Queue()
        self.playing = {}      # nom du fichier -> alias MCI (lu par /api/state)
        self.extra = None      # dossier des fichiers « voix-… » (lecture à voix haute, voix.py)
        self.thread = None
        self.lock = threading.Lock()

    # ---- Fichiers ----
    def list(self, folder=None):
        """Sons ajoutés par la personne (dans data/sons)."""
        try:
            return sorted((n for n in os.listdir(folder or self.folder) if valid_name(n)), key=str.lower)
        except OSError:
            return []

    def included(self):
        mine = {n.lower() for n in self.list()}
        return [n for n in self.list(BASE) if n.lower() not in mine]

    def path(self, name):
        for d in (self.folder, BASE) + ((self.extra,) if self.extra and str(name).startswith("voix-") else ()):
            if valid_name(name) and os.path.isfile(os.path.join(d, name)):
                return os.path.join(d, name)
        raise ValueError(f"son introuvable : {name}")

    def add(self, name, data):
        name = clean_name(name)
        if not valid_name(name):
            raise ValueError("nom de fichier invalide")
        if not data or len(data) > MAX_FILE:
            raise ValueError("fichier vide ou trop gros (20 Mo maximum)")
        if not looks_like_audio(data, name):
            raise ValueError("ce fichier n'est pas un vrai MP3 ou WAV")
        os.makedirs(self.folder, exist_ok=True)
        if sum(os.path.getsize(os.path.join(self.folder, n)) for n in self.list()) + len(data) > MAX_TOTAL:
            raise ValueError("il y a déjà trop de sons : supprimes-en (300 Mo maximum)")
        base, ext = os.path.splitext(name)
        n = 2
        while any(os.path.exists(os.path.join(d, name)) for d in (self.folder, BASE)):  # ne remplace jamais un son existant
            name = f"{base} ({n}){ext}"
            n += 1
        tmp = os.path.join(self.folder, name + ".tmp")
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, os.path.join(self.folder, name))
        return name

    def delete(self, name):
        p = self.path(name)
        if os.path.dirname(p) != self.folder:
            raise ValueError("les sons inclus ne peuvent pas être supprimés")
        if name in self.playing:
            self._order("stop")
        os.remove(p)

    # ---- Lecture ----
    def do(self, a):
        if a.get("do") == "stop":
            return self._order("stop")
        vol = a.get("volume")
        return self._order("play", a.get("file"), self.path(a.get("file")), 100 if vol is None else vol)

    def _order(self, *cmd):
        if os.name != "nt":
            raise OSError("les sons sont gérés sous Windows uniquement")
        with self.lock:
            if not self.thread:
                self.thread = threading.Thread(target=self._loop, daemon=True)
                self.thread.start()
        done, res = threading.Event(), []
        self.q.put((cmd, done, res))
        if done.wait(8) and res:
            raise ValueError(res[0])

    def _loop(self):
        import ctypes
        from ctypes import wintypes
        send = ctypes.windll.winmm.mciSendStringW
        error = ctypes.windll.winmm.mciGetErrorStringW
        user32, msg = ctypes.windll.user32, wintypes.MSG()
        ctypes.windll.ole32.CoInitialize(None)
        count = 0

        def mci(text):
            buf = ctypes.create_unicode_buffer(260)
            code = send(text, buf, 260, None)
            if code:
                err = ctypes.create_unicode_buffer(260)
                error(code, err, 260)
                raise ValueError(f"lecture du son impossible : {err.value or code}")
            return buf.value

        def close(name):
            alias = self.playing.pop(name, None)
            if alias:
                try:
                    mci(f"close {alias}")
                except ValueError:
                    pass

        while True:
            try:
                cmd, done, res = self.q.get(timeout=0.1 if self.playing else None)
            except queue.Empty:
                cmd = None
            if cmd:
                try:
                    if cmd[0] == "stop":
                        for n in list(self.playing):
                            close(n)
                    else:
                        _, name, path, vol = cmd
                        close(name)  # déjà en cours : on le reprend au début
                        while len(self.playing) >= MAX_PLAYING:
                            close(next(iter(self.playing)))
                        count += 1
                        alias = f"streamdeck{count}"
                        mci(f'open "{path}" type mpegvideo alias {alias}')
                        self.playing[name] = alias
                        try:
                            mci(f"setaudio {alias} volume to {int(max(0, min(100, float(vol))) * 10)}")
                            mci(f"play {alias}")
                        except ValueError:
                            close(name)
                            raise
                except Exception as e:
                    res.append(str(e))
                finally:
                    done.set()
            while user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):  # MCI communique par messages Windows
                user32.DispatchMessageW(ctypes.byref(msg))
            for n, alias in list(self.playing.items()):
                try:
                    if mci(f"status {alias} mode") != self._playing_word(mci, alias):
                        close(n)
                except ValueError:
                    close(n)

    @staticmethod
    def _playing_word(mci, alias):
        """Le mot « playing » est traduit selon la langue de Windows : on compare plutôt position et durée."""
        pos, length = int(mci(f"status {alias} position") or 0), int(mci(f"status {alias} length") or 0)
        return mci(f"status {alias} mode") if length and pos < length else None
