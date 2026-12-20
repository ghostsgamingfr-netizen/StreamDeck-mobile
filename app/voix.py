"""
Lecture à voix haute : la voix de Windows (SAPI, ctypes + COM, sans rien installer) écrit un fichier WAV,
joué ensuite comme un son du soundboard (par ce PC ou par OBS, selon ⚙️ › Sons).

Action : {"type": "tts", "message": "{pseudo} dit : {message}", "rate": -5..5, "volume": 0-100, "max": 50-300}
- Le texte des spectateurs n'est JAMAIS lu comme du XML SAPI (SPF_IS_NOT_XML) : pas de balise <volume>, <silence>…
- Les liens sont remplacés par « lien », les répétitions (aaaaaaa, !!!!!!) raccourcies, longueur limitée.
"""
import ctypes
import os
import queue
import re
import threading
import time

FOLDER_KEEP = 6  # fichiers gardés (un son en cours de lecture ne doit pas disparaître)
PREFIX = "voix-"
URL_RE = re.compile(r"(https?://|www\.)\S+", re.I)


def clean_text(text, limit=200):
    t = URL_RE.sub(" lien ", str(text or ""))
    t = re.sub(r"(.)\1{3,}", r"\1\1\1", t)            # aaaaaaaa → aaa
    t = re.sub(r"(\S+)(\s+\1){2,}", r"\1 \1", t)       # mot mot mot mot → mot mot
    t = "".join(c for c in t if c.isprintable())
    t = " ".join(t.split())
    return t[:max(10, min(500, int(limit or 200)))]


def clean_action(a):
    msg = str(a.get("message") or "").strip()[:300]
    if not msg:
        raise ValueError("écris le texte à lire (ex. {pseudo} dit : {message})")
    try:
        rate = max(-5, min(5, int(a.get("rate") or 0)))
        vol = max(0, min(100, int(a.get("volume", 100))))
        mx = max(50, min(300, int(a.get("max") or 200)))
    except (TypeError, ValueError):
        raise ValueError("réglage de voix invalide")
    return {"type": "tts", "message": msg, "rate": rate, "volume": vol, "max": mx}


class GUID(ctypes.Structure):
    _fields_ = [("a", ctypes.c_uint32), ("b", ctypes.c_uint16), ("c", ctypes.c_uint16), ("d", ctypes.c_ubyte * 8)]

    def __init__(self, s):
        super().__init__()
        ctypes.windll.ole32.CLSIDFromString(ctypes.c_wchar_p(s), ctypes.byref(self))


class WAVEFORMATEX(ctypes.Structure):
    _fields_ = [("wFormatTag", ctypes.c_uint16), ("nChannels", ctypes.c_uint16), ("nSamplesPerSec", ctypes.c_uint32),
                ("nAvgBytesPerSec", ctypes.c_uint32), ("nBlockAlign", ctypes.c_uint16), ("wBitsPerSample", ctypes.c_uint16),
                ("cbSize", ctypes.c_uint16)]


def _call(obj, index, *args):
    """Méthode n° index d'une interface COM (obj = adresse de l'interface)."""
    vtbl = ctypes.cast(obj, ctypes.POINTER(ctypes.c_void_p))[0]
    fn = ctypes.cast(vtbl, ctypes.POINTER(ctypes.c_void_p))[index]
    types = [ctypes.c_void_p] + [type(x) if isinstance(x, ctypes._SimpleCData) else ctypes.c_void_p for x in args]
    hr = ctypes.WINFUNCTYPE(ctypes.c_long, *types)(fn)(obj, *[x if isinstance(x, ctypes._SimpleCData) else
                                                              (ctypes.cast(ctypes.byref(x), ctypes.c_void_p) if isinstance(x, ctypes.Structure)
                                                               else x) for x in args])
    if hr < 0:
        raise OSError(f"voix Windows : erreur 0x{hr & 0xFFFFFFFF:08X}")
    return hr


# Interfaces SAPI 5 (sapi.h) : index des méthodes dans la table virtuelle
V_SETOUTPUT, V_SPEAK, V_SETRATE = 13, 20, 28
S_BINDTOFILE, S_CLOSE = 17, 18
SPF_IS_NOT_XML = 0x10
SPFM_CREATE_ALWAYS = 3


class Voice:
    def __init__(self, folder):
        self.folder = folder
        self.q = queue.Queue()
        self.thread = None
        self.lock = threading.Lock()
        self.n = 0

    def make(self, text, rate=0):
        """Texte → chemin d'un fichier WAV (dans le dossier voix/). OSError si la voix de Windows est absente."""
        if os.name != "nt":
            raise OSError("la lecture à voix haute marche sous Windows uniquement")
        with self.lock:
            if not self.thread:
                self.thread = threading.Thread(target=self._loop, daemon=True)
                self.thread.start()
            self.n += 1
            name = f"{PREFIX}{int(time.time())}-{self.n}.wav"
        done, res = threading.Event(), []
        self.q.put((text, rate, os.path.join(self.folder, name), done, res))
        if not done.wait(30):
            raise OSError("la voix de Windows ne répond pas")
        if res:
            raise OSError(res[0])
        self._tidy()
        return name

    def path(self, name):
        p = os.path.join(self.folder, os.path.basename(str(name)))
        if not str(name).startswith(PREFIX) or not os.path.isfile(p):
            raise ValueError("son introuvable")
        return p

    def _tidy(self):
        try:
            files = sorted((n for n in os.listdir(self.folder) if n.startswith(PREFIX)),
                           key=lambda n: os.path.getmtime(os.path.join(self.folder, n)))
            for n in files[:-FOLDER_KEEP]:
                try:
                    os.remove(os.path.join(self.folder, n))
                except OSError:
                    pass  # encore en lecture : supprimé la prochaine fois
        except OSError:
            pass

    def _loop(self):
        ole32 = ctypes.windll.ole32
        ole32.CoInitializeEx(None, 0)
        clsid_voice, iid_voice = GUID("{96749377-3391-11D2-9EE3-00C04F797396}"), GUID("{6C44DF74-72B9-4992-A1EC-EF996E0422D4}")
        clsid_stream, iid_stream = GUID("{715D9C59-4442-11D2-9605-00C04F8EE628}"), GUID("{12E3CCA9-7518-44C5-A5E7-BA5A79CB929E}")
        fmt_id = GUID("{C31ADBAE-527F-4FF5-A230-F62BB61FF70C}")
        wf = WAVEFORMATEX(1, 1, 22050, 44100, 2, 16, 0)
        while True:
            text, rate, out, done, res = self.q.get()
            voice, stream = ctypes.c_void_p(), ctypes.c_void_p()
            try:
                os.makedirs(self.folder, exist_ok=True)
                if ole32.CoCreateInstance(ctypes.byref(clsid_voice), None, 1, ctypes.byref(iid_voice), ctypes.byref(voice)) < 0 \
                        or ole32.CoCreateInstance(ctypes.byref(clsid_stream), None, 1, ctypes.byref(iid_stream), ctypes.byref(stream)) < 0:
                    raise OSError("voix de Windows introuvable (Paramètres › Heure et langue › Voix)")
                _call(stream, S_BINDTOFILE, ctypes.c_wchar_p(out), ctypes.c_int(SPFM_CREATE_ALWAYS), fmt_id, wf, ctypes.c_uint64(0))
                _call(voice, V_SETOUTPUT, stream, ctypes.c_int(1))
                _call(voice, V_SETRATE, ctypes.c_long(int(rate)))
                _call(voice, V_SPEAK, ctypes.c_wchar_p(text), ctypes.c_uint32(SPF_IS_NOT_XML), ctypes.c_void_p())
                _call(stream, S_CLOSE)
            except Exception as e:  # noqa: BLE001
                res.append(str(e) if isinstance(e, OSError) else f"voix de Windows : {e}")
            finally:
                for obj in (stream, voice):
                    if obj.value:
                        try:
                            _call(obj, 2)  # Release
                        except OSError:
                            pass
                done.set()
