#!/usr/bin/env python3
"""
Stream Deck mobile — serveur PC.
Python 3.8+ ; aucune dépendance à installer (bibliothèque standard uniquement).

Lance :  python server.py
Compatible OBS Studio et Streamlabs Desktop (champ "logiciel" de config.json).
Puis ouvre sur ton téléphone l'adresse affichée dans la console (même Wi-Fi que le PC).
"""
import base64
import copy
import hashlib
import json
import os
import platform
import re
import secrets
import shlex
import shutil
import socket
import struct
import subprocess
import sys
import threading
import time
import webbrowser


def _fix_ssl_dlls():
    """Anaconda lancé sans console (pythonw) ne trouve pas libssl/libcrypto (dans Library\\bin) :
    sans elles, Python ne connaît pas https (« unknown url type: https »). À faire AVANT http/urllib."""
    if os.name != "nt":
        return
    try:
        import ssl  # noqa: F401
        return
    except ImportError:
        pass
    for base in {sys.prefix, sys.base_prefix, os.path.dirname(sys.executable)}:
        d = os.path.join(base, "Library", "bin")
        if os.path.isdir(d):
            os.environ["PATH"] = d + os.pathsep + os.environ.get("PATH", "")
            try:
                os.add_dll_directory(d)
            except (AttributeError, OSError):
                pass


_fix_ssl_dlls()

# Python « embarqué » (installateur) : le dossier du script n'est pas ajouté tout seul à sys.path
_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer  # noqa: E402
from urllib.parse import parse_qs, unquote, urlparse  # noqa: E402

import hue  # noqa: E402
import tuya  # noqa: E402
import evenements  # noqa: E402
import eventsub  # noqa: E402
import objectifs  # noqa: E402
import voix  # noqa: E402
import commandes  # noqa: E402
import resume  # noqa: E402
import chat_ecran  # noqa: E402
import alertes  # noqa: E402
import messages_auto  # noqa: E402
import youtube  # noqa: E402
import licence  # noqa: E402
import sequence  # noqa: E402
import maj  # noqa: E402
import sante  # noqa: E402
import sauvegarde  # noqa: E402
import sons  # noqa: E402
import sons_obs  # noqa: E402
import twitch  # noqa: E402

# app/  = le programme (remplaçable par une nouvelle version)
# data/ = les fichiers propres à chaque personne (config, affichage, compte Twitch) : à garder lors d'une mise à jour
APP_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(APP_DIR)


def _data_dir():
    if "--data" in sys.argv:
        i = sys.argv.index("--data")
        if i + 1 < len(sys.argv):
            return os.path.abspath(sys.argv[i + 1])
    return os.path.abspath(os.environ.get("STREAMDECK_DATA") or os.path.join(ROOT, "data"))


DATA_DIR = _data_dir()
CONFIG_PATH = os.path.join(DATA_DIR, "config.json")
BACKUP_PATH = os.path.join(DATA_DIR, "config.sauvegarde.json")
UI_PATH = os.path.join(DATA_DIR, "affichage.json")  # disposition de l'interface web (panneaux, zoom, chat…)
TWITCH_PATH = os.path.join(DATA_DIR, "twitch.json")  # connexion au compte Twitch (secret : ne jamais partager)
HUE_PATH = os.path.join(DATA_DIR, "hue.json")  # association avec le pont Philips Hue (clé secrète)
LICENCE_PATH = os.path.join(DATA_DIR, "licence.json")  # code d'activation
TUYA_PATH = os.path.join(DATA_DIR, "tuya.json")  # lampes LSC / Smart Life et leurs clés (secret)
SOUNDS_DIR = os.path.join(DATA_DIR, "sons")  # sons du soundboard
EXAMPLE_PATH = os.path.join(APP_DIR, "config.exemple.json")
WEB_DIR = os.path.join(APP_DIR, "web")
USER_FILES = ("config.json", "affichage.json", "config.sauvegarde.json", "twitch.json")


def prepare_data():
    """Crée data/ au premier lancement ; récupère les fichiers d'une ancienne version (rangés à côté de server.py)."""
    os.makedirs(DATA_DIR, exist_ok=True)
    for name in USER_FILES:
        dst = os.path.join(DATA_DIR, name)
        for old in (os.path.join(ROOT, name), os.path.join(APP_DIR, name)):
            if not os.path.exists(dst) and os.path.isfile(old):
                shutil.move(old, dst)
                print(f"  {name} déplacé dans {DATA_DIR}")
    if not os.path.exists(CONFIG_PATH):
        shutil.copyfile(EXAMPLE_PATH, CONFIG_PATH)
        print(f"  Première utilisation : configuration créée dans {CONFIG_PATH}")
        print("  Règle l'adresse et le mot de passe d'OBS dans ⚙️ (en haut à droite de la page).")
SYSTEM = platform.system()
IS_WIN = SYSTEM == "Windows"


# --------------------------------------------------------------------------- #
#  Configuration (rechargée automatiquement quand config.json change)
# --------------------------------------------------------------------------- #
class Config:
    def __init__(self, path):
        self.path = path
        self.mtime = None
        self.data = {}
        self.lock = threading.Lock()
        self.get()

    def get(self):
        with self.lock:
            mtime = os.path.getmtime(self.path)
            if mtime != self.mtime:
                with open(self.path, encoding="utf-8") as f:
                    data = json.load(f)
                if not data.get("token"):
                    data["token"] = secrets.token_hex(4)
                    with open(self.path, "w", encoding="utf-8") as f:
                        json.dump(data, f, indent=2, ensure_ascii=False)
                    mtime = os.path.getmtime(self.path)
                self.data, self.mtime = data, mtime
                OBS.configure(data.get("obs", {}))
                SL.configure(data.get("streamlabs", {}))
            return self.data


def current_app(cfg):
    app = str(cfg.get("logiciel", "obs")).lower().replace(" ", "")
    return "streamlabs" if app.startswith("streamlabs") or app == "slobs" else "obs"


# --------------------------------------------------------------------------- #
#  Client WebSocket minimal (commun à OBS et Streamlabs)
# --------------------------------------------------------------------------- #
class StreamError(Exception):
    pass


class WSClient:
    name = "?"
    hint = ""

    def __init__(self):
        self.lock = threading.Lock()
        self.sock = None
        self.buf = b""
        self.req_id = 0
        self.host, self.port, self.secret = "127.0.0.1", 0, ""
        self.last_fail = 0.0
        self.last_err = ""

    def configure_conn(self, host, port, secret):
        if (host, port, secret) != (self.host, self.port, self.secret):
            with self.lock:
                self._close()
                self.host, self.port, self.secret = host, port, secret
                self.last_fail = 0

    def _close(self):
        if self.sock:
            try:
                self.sock.close()
            except OSError:
                pass
        self.sock, self.buf = None, b""

    def _recv_exact(self, n):
        while len(self.buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise StreamError(f"connexion {self.name} fermée")
            self.buf += chunk
        data, self.buf = self.buf[:n], self.buf[n:]
        return data

    def _send_frame(self, payload, opcode=0x1):
        n = len(payload)
        header = bytes([0x80 | opcode])
        if n < 126:
            header += bytes([0x80 | n])
        elif n < 65536:
            header += bytes([0x80 | 126]) + struct.pack(">H", n)
        else:
            header += bytes([0x80 | 127]) + struct.pack(">Q", n)
        mask = os.urandom(4)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self.sock.sendall(header + mask + masked)

    def _close_reason(self, code, reason):
        return f"{self.name} a fermé la connexion ({code} {reason})"

    def _recv_message(self):
        message = b""
        while True:
            b0, b1 = self._recv_exact(2)
            fin, opcode, length = b0 & 0x80, b0 & 0x0F, b1 & 0x7F
            if length == 126:
                length = struct.unpack(">H", self._recv_exact(2))[0]
            elif length == 127:
                length = struct.unpack(">Q", self._recv_exact(8))[0]
            mask = self._recv_exact(4) if b1 & 0x80 else None
            payload = self._recv_exact(length)
            if mask:
                payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
            if opcode == 0x8:  # close
                code = struct.unpack(">H", payload[:2])[0] if len(payload) >= 2 else 0
                raise StreamError(self._close_reason(code, payload[2:].decode(errors="ignore")))
            if opcode == 0x9:  # ping
                self._send_frame(payload, 0xA)
                continue
            if opcode == 0xA:  # pong
                continue
            message += payload
            if fin:
                text = message.decode("utf-8").strip()
                if not text:  # message vide (heartbeat) : on attend le suivant
                    message = b""
                    continue
                return json.loads(text)

    def _send_json(self, obj):
        self._send_frame(json.dumps(obj).encode("utf-8"))

    def _handshake(self, path, protocol=None):
        self.sock = socket.create_connection((self.host, self.port), timeout=3)
        key = base64.b64encode(os.urandom(16)).decode()
        req = (f"GET {path} HTTP/1.1\r\nHost: {self.host}:{self.port}\r\n"
               "Upgrade: websocket\r\nConnection: Upgrade\r\n"
               f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n")
        if protocol:
            req += f"Sec-WebSocket-Protocol: {protocol}\r\n"
        self.sock.sendall((req + "\r\n").encode())
        raw = b""
        while b"\r\n\r\n" not in raw:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise StreamError(f"handshake {self.name} refusé")
            raw += chunk
        head, self.buf = raw.split(b"\r\n\r\n", 1)
        status = head.split(b"\r\n")[0].decode(errors="ignore")
        if " 101 " not in status + " ":
            raise StreamError(f"handshake {self.name} refusé ({status})")

    def _login(self):
        raise NotImplementedError

    def _open(self):
        if time.time() - self.last_fail < 3:
            raise StreamError(self.last_err)
        try:
            self._login()
            self.sock.settimeout(5)
        except (OSError, StreamError, ValueError) as e:
            self._close()
            self.last_fail = time.time()
            if isinstance(e, (ConnectionRefusedError, socket.timeout)):
                self.last_err = f"{self.name} injoignable ({self.name} est lancé ? {self.hint})"
            else:
                self.last_err = str(e) or e.__class__.__name__
            raise StreamError(self.last_err)

    def _exchange(self, msg, is_reply):
        """Envoie msg et attend la réponse correspondante (ignore les événements)."""
        if not self.sock:
            self._open()
        try:
            self._send_json(msg)
            while True:
                resp = self._recv_message()
                if is_reply(resp):
                    return resp
        except (OSError, StreamError, ValueError) as e:
            self._close()
            raise StreamError(f"connexion {self.name} perdue ({e})")


# --------------------------------------------------------------------------- #
#  OBS Studio (obs-websocket v5, OBS 28+ : Outils > Paramètres du serveur WebSocket)
# --------------------------------------------------------------------------- #
class OBSClient(WSClient):
    name = "OBS"
    hint = "serveur WebSocket activé dans Outils ?"

    def configure(self, cfg):
        self.configure_conn(cfg.get("host", "127.0.0.1"), int(cfg.get("port", 4455)), cfg.get("password", ""))

    def _close_reason(self, code, reason):
        if code == 4009:
            return "mot de passe OBS WebSocket incorrect"
        return super()._close_reason(code, reason)

    def _login(self):
        self._handshake("/", "obswebsocket.json")
        hello = self._recv_message()["d"]
        identify = {"rpcVersion": 1, "eventSubscriptions": 0}
        auth = hello.get("authentication")
        if auth:
            if not self.secret:
                raise StreamError("OBS demande un mot de passe : renseigne-le dans ⚙️ › Connexion au logiciel de stream")
            secret = base64.b64encode(hashlib.sha256((self.secret + auth["salt"]).encode()).digest()).decode()
            identify["authentication"] = base64.b64encode(
                hashlib.sha256((secret + auth["challenge"]).encode()).digest()).decode()
        self._send_json({"op": 1, "d": identify})
        if self._recv_message().get("op") != 2:
            raise StreamError("identification OBS échouée")

    def request(self, request_type, data=None):
        with self.lock:
            self.req_id += 1
            rid = str(self.req_id)
            msg = {"requestType": request_type, "requestId": rid}
            if data:
                msg["requestData"] = data
            resp = self._exchange({"op": 6, "d": msg},
                                  lambda r: r.get("op") == 7 and r["d"].get("requestId") == rid)
        d = resp["d"]
        status = d.get("requestStatus", {})
        if not status.get("result"):
            raise StreamError(status.get("comment") or f"requête {request_type} refusée (code {status.get('code')})")
        return d.get("responseData") or {}


# --------------------------------------------------------------------------- #
#  Streamlabs Desktop (Paramètres > Contrôle à distance > QR code > afficher les détails)
# --------------------------------------------------------------------------- #
class StreamlabsClient(WSClient):
    name = "Streamlabs"
    hint = "contrôle à distance activé dans les paramètres ?"

    def configure(self, cfg):
        self.configure_conn(cfg.get("host", "127.0.0.1"), int(cfg.get("port", 59650)), cfg.get("token", ""))

    def _rpc(self, resource, method, args=None, compact=False):
        self.req_id += 1
        rid = self.req_id
        params = {"resource": resource, "args": list(args or [])}
        if compact:
            params["compactMode"] = True
        resp = self._exchange({"jsonrpc": "2.0", "id": rid, "method": method, "params": params},
                              lambda r: r.get("id") == rid)
        if resp.get("error"):
            err = resp["error"]
            raise StreamError(err.get("message") if isinstance(err, dict) else str(err))
        return resp.get("result")

    def _login(self):
        if not self.secret:
            raise StreamError("token Streamlabs manquant : renseigne-le dans ⚙️ › Connexion au logiciel de stream")
        self._handshake("/api/websocket")
        self.req_id += 1
        rid = self.req_id
        self._send_json({"jsonrpc": "2.0", "id": rid, "method": "auth",
                         "params": {"resource": "TcpServerService", "args": [self.secret]}})
        while True:
            resp = self._recv_message()
            if resp.get("id") == rid:
                break
        if resp.get("error") or resp.get("result") is False:
            raise StreamError("token Streamlabs incorrect (Paramètres > Contrôle à distance)")

    def call(self, resource, method, args=None, compact=False):
        with self.lock:
            return self._rpc(resource, method, args, compact)


OBS = OBSClient()
SL = StreamlabsClient()


# --------------------------------------------------------------------------- #
#  Raccourcis clavier
# --------------------------------------------------------------------------- #
VK = {
    "ctrl": 0x11, "shift": 0x10, "alt": 0x12, "win": 0x5B,
    "enter": 0x0D, "esc": 0x1B, "tab": 0x09, "space": 0x20, "backspace": 0x08,
    "delete": 0x2E, "insert": 0x2D, "home": 0x24, "end": 0x23,
    "pageup": 0x21, "pagedown": 0x22, "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28,
    "printscreen": 0x2C,
    "volume_mute": 0xAD, "volume_down": 0xAE, "volume_up": 0xAF,
    "media_next": 0xB0, "media_prev": 0xB1, "media_stop": 0xB2, "media_play_pause": 0xB3,
}
VK.update({f"f{i}": 0x6F + i for i in range(1, 25)})
VK.update({f"numpad{i}": 0x60 + i for i in range(10)})
EXTENDED = {0x2E, 0x2D, 0x24, 0x23, 0x21, 0x22, 0x25, 0x26, 0x27, 0x28, 0x5B, 0x2C,
            0xAD, 0xAE, 0xAF, 0xB0, 0xB1, 0xB2, 0xB3}
XDOTOOL = {"ctrl": "ctrl", "win": "super", "esc": "Escape", "enter": "Return",
           "volume_mute": "XF86AudioMute", "volume_down": "XF86AudioLowerVolume",
           "volume_up": "XF86AudioRaiseVolume", "media_next": "XF86AudioNext",
           "media_prev": "XF86AudioPrev", "media_stop": "XF86AudioStop",
           "media_play_pause": "XF86AudioPlay", "printscreen": "Print",
           "pageup": "Prior", "pagedown": "Next", "backspace": "BackSpace",
           "delete": "Delete", "space": "space", "tab": "Tab"}


def press_hotkey(keys):
    if isinstance(keys, str):
        keys = keys.split("+")
    keys = [k.strip().lower() for k in keys if k.strip()]
    if IS_WIN:
        import ctypes
        user32 = ctypes.windll.user32
        codes = []
        for k in keys:
            if k in VK:
                codes.append(VK[k])
            elif len(k) == 1 and k.isalnum():
                codes.append(ord(k.upper()))
            else:
                raise ValueError(f"touche inconnue : {k}")
        for c in codes:
            user32.keybd_event(c, 0, 0x1 if c in EXTENDED else 0, 0)
            time.sleep(0.01)
        time.sleep(0.03)
        for c in reversed(codes):
            user32.keybd_event(c, 0, (0x1 if c in EXTENDED else 0) | 0x2, 0)
    elif SYSTEM == "Linux":
        combo = "+".join(XDOTOOL.get(k, k.upper() if k.startswith("f") and k[1:].isdigit() else k) for k in keys)
        subprocess.run(["xdotool", "key", combo], check=True)
    else:
        raise OSError("les raccourcis clavier sont gérés sous Windows et Linux (xdotool)")


# --------------------------------------------------------------------------- #
#  Actions "stream" : identiques pour OBS et Streamlabs
# --------------------------------------------------------------------------- #
def _sl_find(items, name, kind):
    for it in items or []:
        if it.get("name") == name:
            return it
    names = ", ".join(sorted(str(i.get("name")) for i in items or [])) or "aucune"
    raise StreamError(f"{kind} « {name} » introuvable dans Streamlabs (disponibles : {names})")


def _sl_audio(name):
    return _sl_find(SL.call("AudioService", "getSources"), name, "source audio")


def _need(action, key):
    if not action.get(key):
        raise ValueError(f"il manque le champ « {key} » dans l'action")
    return action[key]


def scene_items(scene):
    """Sources d'une scène OBS, groupes compris : [(scène ou groupe qui la contient, identifiant, nom, visible)]."""
    out = []
    for it in OBS.request("GetSceneItemList", {"sceneName": scene}).get("sceneItems", []):
        out.append((scene, it.get("sceneItemId"), it.get("sourceName"), bool(it.get("sceneItemEnabled"))))
        if it.get("isGroup"):
            for g in OBS.request("GetGroupSceneItemList", {"sceneName": it["sourceName"]}).get("sceneItems", []):
                out.append((it["sourceName"], g.get("sceneItemId"), g.get("sourceName"), bool(g.get("sceneItemEnabled"))))
    return out[::-1]  # dans l'ordre affiché par OBS


def show_source(do, scene, source):
    """Affiche / masque une source. scene vide = la scène affichée à ce moment-là."""
    if not scene:
        r = OBS.request("GetCurrentProgramScene")
        scene = r.get("currentProgramSceneName") or r.get("sceneName")
    items = scene_items(scene)
    found = [i for i in items if i[2] == source]
    if not found:
        raise StreamError(f"source « {source} » introuvable dans la scène « {scene} » (disponibles : "
                          f"{', '.join(dict.fromkeys(str(i[2]) for i in items)) or 'aucune'})")
    on = do == "show_source" or do == "toggle_source" and not any(i[3] for i in found)
    for where, num, _, visible in found:
        if visible != on:
            OBS.request("SetSceneItemEnabled", {"sceneName": where, "sceneItemId": num, "sceneItemEnabled": on})


_SCENES = {"t": 0, "list": []}


def obs_scene_names():
    """Scènes d'OBS (cache 10 s) : la page propose un bouton pour une scène ajoutée dans OBS."""
    if time.time() - _SCENES["t"] > 10:
        try:
            _SCENES["list"] = [s["sceneName"] for s in OBS.request("GetSceneList").get("scenes", []) if s.get("sceneName")][::-1]
        except StreamError:
            pass
        _SCENES["t"] = time.time()
    return _SCENES["list"]


def visible_states(cfg, current):
    """État des boutons « visible:SCÈNE<tab>SOURCE » : {"SCÈNE<tab>SOURCE": True, False ou None si introuvable}."""
    wanted = {str(b.get("state"))[8:] for p in cfg.get("pages", []) for b in p.get("buttons", [])
              if str(b.get("state") or "").startswith("visible:") and "\t" in str(b["state"])}
    cache, out = {}, {}
    for w in sorted(wanted):
        scene, source = w.split("\t", 1)
        scene = scene or current
        try:
            if scene not in cache:
                cache[scene] = scene_items(scene)
            vis = [i[3] for i in cache[scene] if i[2] == source]
            out[w] = any(vis) if vis else None
        except StreamError:
            out[w] = None
    return out


def items_by_scene(cfg):
    """Sources de chaque scène, pour les proposer dans l'éditeur."""
    if current_app(cfg) != "obs":
        return {}
    try:
        return {s["sceneName"]: list(dict.fromkeys(str(i[2]) for i in scene_items(s["sceneName"])))
                for s in OBS.request("GetSceneList").get("scenes", [])[::-1]}
    except StreamError:
        return {}


def stream_action(action, cfg):
    do = action.get("do")
    if do in SOURCE_DO:
        if current_app(cfg) != "obs":
            raise ValueError("afficher ou masquer une source n'est possible qu'avec OBS Studio")
        return show_source(do, action.get("scene"), _need(action, "source"))
    if current_app(cfg) == "obs":
        simple = {"toggle_stream": "ToggleStream", "start_stream": "StartStream", "stop_stream": "StopStream",
                  "toggle_record": "ToggleRecord", "start_record": "StartRecord", "stop_record": "StopRecord",
                  "save_replay": "SaveReplayBuffer", "start_replay": "StartReplayBuffer",
                  "stop_replay": "StopReplayBuffer"}
        if do in simple:
            return OBS.request(simple[do])
        if do == "scene":
            return OBS.request("SetCurrentProgramScene", {"sceneName": _need(action, "scene")})
        if do == "toggle_mute":
            return OBS.request("ToggleInputMute", {"inputName": _need(action, "source")})
        if do in ("mute", "unmute"):
            return OBS.request("SetInputMute", {"inputName": _need(action, "source"), "inputMuted": do == "mute"})
    else:
        if do in ("toggle_stream", "start_stream", "stop_stream", "toggle_record", "start_record", "stop_record"):
            if not do.startswith("toggle"):  # Streamlabs n'a que "toggle" : on vérifie l'état avant
                model = SL.call("StreamingService", "getModel")
                key = "streamingStatus" if do.endswith("stream") else "recordingStatus"
                running = model.get(key) not in ("offline", None)
                if running == do.startswith("start"):
                    return None
            return SL.call("StreamingService", "toggleStreaming" if do.endswith("stream") else "toggleRecording")
        if do == "save_replay":
            return SL.call("StreamingService", "saveReplay")
        if do == "start_replay":
            return SL.call("StreamingService", "startReplayBuffer")
        if do == "stop_replay":
            return SL.call("StreamingService", "stopReplayBuffer")
        if do == "scene":
            scene = _sl_find(SL.call("ScenesService", "getScenes", compact=False), _need(action, "scene"), "scène")
            return SL.call("ScenesService", "makeSceneActive", [scene["id"]])
        if do in ("toggle_mute", "mute", "unmute"):
            src = _sl_audio(_need(action, "source"))
            muted = (not src.get("muted")) if do == "toggle_mute" else do == "mute"
            return SL.call(src["resourceId"], "setMuted", [muted])
    raise ValueError(f"action stream inconnue : {do}")


def launch(action):
    path = os.path.expandvars(os.path.expanduser(action["path"]))
    args = [os.path.expandvars(a) for a in action.get("args", [])]
    cwd = action.get("cwd") or (os.path.dirname(path) if os.path.isfile(path) else None)
    if IS_WIN:
        if path.lower().endswith(".exe") or args:
            flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            subprocess.Popen([path, *args], cwd=cwd, creationflags=flags, close_fds=True)
        else:
            os.startfile(path)  # raccourcis .lnk, dossiers, documents…
    elif os.path.isfile(path) and os.access(path, os.X_OK):
        subprocess.Popen([path, *args], cwd=cwd, start_new_session=True)
    else:
        opener = "open" if SYSTEM == "Darwin" else "xdg-open"
        subprocess.Popen([opener, path, *args], start_new_session=True)


# --------------------------------------------------------------------------- #
#  Minuteurs (actions différées, ex. couper le live 2 minutes après la scène de fin)
# --------------------------------------------------------------------------- #
TIMERS = {}  # id -> (threading.Timer, heure de fin, libellé)
TIMERS_LOCK = threading.Lock()


def cancel_timer(tid=None):
    with TIMERS_LOCK:
        for i in (list(TIMERS) if tid is None else [tid]):
            t = TIMERS.pop(i, None)
            if t:
                t[0].cancel()
                print(f"[minuteur] « {t[2]} » annulé")


def schedule(action, cfg):
    tid = action.get("id", "minuteur")
    label = action.get("label") or tid
    delay = float(action.get("ms", 0)) / 1000
    cancel_timer(tid)

    def fire():
        with TIMERS_LOCK:
            TIMERS.pop(tid, None)
        cfg_now = CONFIG.get()
        wanted = action.get("si_scene")
        if wanted:  # sécurité : on n'agit que si on est toujours sur cette scène
            scene = get_state(cfg_now).get("scene")
            if scene != wanted:
                print(f"[minuteur] « {label} » ignoré : scène actuelle « {scene} » au lieu de « {wanted} »")
                return
        try:
            run_action({"type": "multi", "steps": action.get("steps", [])}, cfg_now)
            print(f"[minuteur] « {label} » exécuté")
        except Exception as e:
            print(f"[minuteur] « {label} » ERREUR : {e}")

    timer = threading.Timer(delay, fire)
    timer.daemon = True
    with TIMERS_LOCK:
        TIMERS[tid] = (timer, time.time() + delay, label)
    timer.start()


TWITCH = None
HUE = None
LSC = None
LICENCE = None  # code d'activation : sans lui, tout est bloqué
EVENTS = None  # réactions au live (subs, bits, raids)
ESUB = None  # follows et points de chaîne (EventSub, compte Twitch connecté)
COMMANDS = None  # commandes du chat (!discord…)
RESUME = None  # résumé de fin de live
AUTO = None  # messages automatiques dans le chat Twitch
YOUTUBE = None  # chat YouTube (lecture, réactions)
SEQ = sequence.Sequences()
HEALTH = sante.Health()
SOUNDS = sons.Sounds(SOUNDS_DIR)
ALERTS = alertes.Alerts(os.path.join(DATA_DIR, "alertes"), os.path.join(DATA_DIR, "alertes.json"))  # alertes à l'écran (OBS)
GOALS = objectifs.Goals(os.path.join(DATA_DIR, "objectifs.json"))  # objectifs à l'écran (OBS)
VOICE = voix.Voice(os.path.join(DATA_DIR, "voix"))  # lecture à voix haute (voix de Windows)
SOUNDS.extra = VOICE.folder
RESTORE = {}  # sauvegarde vérifiée, en attente de confirmation
UPDATER = None
ONLINE = None  # recherche de nouvelles versions sur GitHub
RESTART = None  # fonction qui relance le serveur (définie dans main)
VERSION = maj.version()  # version qui TOURNE (lue une seule fois)
NUMBER = maj.number()  # son numéro, ex. "1.3"


def read_notes():
    """Nouveautés de cette version (app/nouveautes.txt, écrit par dev/publier.py) : fenêtre d'accueil."""
    try:
        with open(os.path.join(APP_DIR, "nouveautes.txt"), encoding="utf-8") as f:
            return f.read().strip()[:3000]
    except OSError:
        return ""


NOTES = read_notes()
TWITCH_TOGGLES = {"slow": "slow_mode", "emote_only": "emote_mode", "sub_only": "subscriber_mode",
                  "followers_only": "follower_mode", "unique": "unique_chat_mode"}
TWITCH_DO = ("marker", "commercial", "clear", "raid", "unraid", "say", "announce", "clip", "poll", "prediction") + tuple(TWITCH_TOGGLES)


def twitch_action(a, cfg):
    do = a.get("do")
    if do not in TWITCH_DO:
        raise ValueError(f"action Twitch inconnue : {do}")
    own = (TWITCH.data or {}).get("login")
    ch = a.get("channel") or own or cfg.get("twitch")
    if do in TWITCH_TOGGLES:
        key = TWITCH_TOGGLES[do]
        cur = TWITCH.do({"action": "get_settings", "channel": ch})["settings"]
        req = {"action": "settings", "channel": ch, key: not cur.get(key)}
        if do == "slow" and req[key]:
            req["slow_mode_wait_time"] = int(a.get("seconds") or 30)
        return TWITCH.do(req)
    if do == "clip":
        res = TWITCH.do({"action": "clip", "channel": ch})
        if a.get("share") and res.get("url"):
            TWITCH.do({"action": "say", "channel": ch, "message": "🎬 Clip : " + res["url"]})
            res["info"] += " et lien envoyé dans le chat"
        return res
    if do == "poll":
        return TWITCH.do({"action": "poll_create", "title": a.get("title"), "choices": a.get("choices"), "duration": a.get("duration")})
    if do == "prediction":
        return TWITCH.do({"action": "prediction_create", "title": a.get("title"), "outcomes": a.get("outcomes"),
                          "window": a.get("window")})
    req = {k: v for k, v in a.items() if k not in ("type", "do")}
    req.update({"action": do, "channel": ch})
    return TWITCH.do(req)


def esub_wanted(cfg):
    """Ce qu'il faut recevoir de Twitch hors du chat : follows / points de chaîne (réactions, objectifs à l'écran)."""
    return evenements.wants_eventsub(cfg) | GOALS_NEED()


def GOALS_NEED():
    return GOALS.need()[0]


def obs_view_url():
    """Adresse de ce serveur vue depuis le PC d'OBS : celle de notre côté de la connexion à OBS."""
    try:
        ip = OBS.sock.getsockname()[0]
    except (AttributeError, OSError):
        ip = lan_ip()
    return f"http://{ip}:{CONFIG.get().get('port', 8765)}"


OBS_SOUNDS = sons_obs.ObsSounds(lambda t, d=None: OBS.request(t, d), obs_view_url)
OBS_ALERTS = alertes.ObsAlerts(lambda t, d=None: OBS.request(t, d))


def alerts_url(base=None):
    """Adresse de la page d'alertes (sans le code d'accès du Stream Deck : seulement la clé des alertes)."""
    return f"{base or obs_view_url()}/alertes?k={ALERTS.key()}"


def stop_sounds():
    if SOUNDS.playing:
        SOUNDS.do({"do": "stop"})
    OBS_SOUNDS.stop()


def sound_action(action, cfg):
    if action.get("do") == "stop":
        return stop_sounds()
    s = sons_obs.settings(cfg)
    vol = action.get("volume")
    vol = (100 if vol is None else float(vol)) * s["volume"] / 100
    SOUNDS.path(action.get("file"))  # message clair si le fichier a disparu
    in_obs = s["sortie"] == "obs" and current_app(cfg) == "obs"
    if in_obs:
        OBS_SOUNDS.play(action["file"], vol)
    if not in_obs or s["pc_aussi"]:
        SOUNDS.do({**action, "volume": vol})


LOCKED = "Stream Deck bloqué : il faut un code d'activation"


def obs_hotkeys(cfg):
    """Noms des raccourcis d'OBS (et de ses plugins) pour l'éditeur ; [] si OBS n'est pas joignable."""
    if current_app(cfg) != "obs":
        return []
    try:
        names = OBS.request("GetHotkeyList").get("hotkeys") or []
    except StreamError:
        return []
    return sorted({str(n) for n in names if isinstance(n, str) and 0 < len(n) <= 200})


# Plugins OBS qui acceptent des ordres par obs-websocket (CallVendorRequest). obs-websocket ne sait pas lister
# les plugins de ce genre : chacun est ajouté à la main, d'après son code source.
PLUGINS = {"multistream": ("aitum-multistream", "Aitum Multistream (ou Aitum Stream Suite)"), "vertical": ("aitum-vertical-canvas", "Aitum Vertical"),
           "suite": ("aitum-stream-suite", "Aitum Stream Suite")}  # Stream Suite remplace Multistream + Vertical depuis fin 2026
MULTI_DO = ("toggle", "start", "stop")
MULTI_PREFIX = "aitum_multi_output_"  # nom des sorties créées par Aitum Multistream dans OBS
VERTICAL_DO = ("toggle_streaming", "start_streaming", "stop_streaming", "toggle_recording", "start_recording", "stop_recording",
               "save_backtrack", "start_backtrack", "stop_backtrack", "scene")


def plugin_call(cfg, plugin, request, data=None):
    vendor, title = PLUGINS[plugin]
    if current_app(cfg) != "obs":
        raise StreamError(f"le plugin {title} ne marche qu'avec OBS Studio")
    try:
        r = OBS.request("CallVendorRequest", {"vendorName": vendor, "requestType": request, "requestData": data or {}})
    except StreamError as e:
        if "vendor" in str(e).lower() or "604" in str(e) or "600" in str(e):
            raise StreamError(f"plugin {title} introuvable dans OBS (installé ? à jour ?)") from None
        raise
    resp = r.get("responseData") or {}
    if resp.get("success") is False:
        raise StreamError(f"{title} : {resp.get('error') or 'refusé'}")
    return resp


_MS_KIND = {"t": 0.0, "v": None}


def ms_kind(cfg):
    """"suite" si Aitum Stream Suite répond, sinon "old" (ancien Aitum Multistream). Gardé 30 s."""
    if _MS_KIND["v"] and time.time() - _MS_KIND["t"] < 30:
        return _MS_KIND["v"]
    try:
        plugin_call(cfg, "suite", "version")
        v = "suite"
    except StreamError as e:
        if "introuvable" not in str(e):
            raise
        v = "old"
    _MS_KIND.update(t=time.time(), v=v)
    return v


def _ms_raw(cfg):
    """(type de plugin, sorties brutes du plugin)."""
    kind = ms_kind(cfg)
    out = plugin_call(cfg, "suite" if kind == "suite" else "multistream", "get_outputs").get("outputs") or []
    return kind, [o for o in out if isinstance(o, dict) and o.get("name")]


def multistream_outputs(cfg):
    """Plateformes réglées dans Aitum Multistream / Stream Suite : [{"name", "vertical"}]."""
    kind, out = _ms_raw(cfg)
    if kind == "suite":  # Stream Suite liste aussi les enregistrements : on garde ce qui diffuse
        out = [o for o in out if str(o.get("type") or "stream").lower() not in ("record", "backtrack", "virtual_cam")]
    return [{"name": str(o["name"])[:100], "vertical": bool(o.get("vertical"))} for o in out]


def multistream_active(cfg):
    """{plateforme: en live ?}. Stream Suite donne l'état ; l'ancien plugin non : on lit les sorties d'OBS."""
    if ms_kind(cfg) == "suite":
        return {str(o["name"]): bool(o.get("active")) for o in _ms_raw(cfg)[1]}
    outs = OBS.request("GetOutputList").get("outputs") or []
    return {o["outputName"][len(MULTI_PREFIX):]: bool(o.get("outputActive")) for o in outs
            if isinstance(o, dict) and str(o.get("outputName") or "").startswith(MULTI_PREFIX)}


def multistream_action(a, cfg):
    suite = ms_kind(cfg) == "suite"
    names = [o["name"] for o in multistream_outputs(cfg)] if a["name"] == "*" else [a["name"]]
    if not names:
        raise StreamError("aucune plateforme réglée dans Aitum Multistream / Stream Suite")
    on = a["do"] == "start"
    if a["do"] == "toggle":
        live = multistream_active(cfg)
        on = not any(live.get(n) for n in names)
    if suite and a["name"] == "*":
        plugin_call(cfg, "suite", "start_all_streams" if on else "stop_all_streams")
        return
    for n in names:
        if suite:
            plugin_call(cfg, "suite", "start_output" if on else "stop_output", {"output": n})
        else:
            plugin_call(cfg, "multistream", "start_output" if on else "stop_output", {"name": n})


def _suite_outputs(cfg, kind):
    """Sorties Stream Suite d'un type : record | backtrack | stream."""
    return [o for o in _ms_raw(cfg)[1] if str(o.get("type") or "").lower() == kind]


def _suite_canvas(cfg):
    """Nom du premier canevas en plus (la verticale) dans Stream Suite, "" s'il n'y en a pas."""
    for c in plugin_call(cfg, "suite", "get_canvas").get("canvas") or []:
        if isinstance(c, dict) and c.get("name") and c.get("type") != "clone":
            return str(c["name"])
    return ""


def vertical_action(a, cfg):
    do = a["do"]
    if ms_kind(cfg) != "suite":  # ancien plugin Aitum Vertical
        if do == "scene":
            plugin_call(cfg, "vertical", "switch_scene", {"scene": a["scene"]})
        else:
            plugin_call(cfg, "vertical", do)
        return
    # Aitum Stream Suite : scène du canevas vertical, sorties « enregistrement » et « backtrack »
    if do == "scene":
        plugin_call(cfg, "suite", "switch_scene", {"scene": a["scene"], "canvas": _suite_canvas(cfg)})
        return
    if do.endswith("_streaming"):
        raise StreamError("avec Aitum Stream Suite, lance le live vertical avec un bouton Multistream (choisis la plateforme verticale)")
    kind = "record" if do.endswith("_recording") else "backtrack"
    outs = _suite_outputs(cfg, kind)
    if not outs:
        raise StreamError(f"aucune sortie « {'enregistrement' if kind == 'record' else 'backtrack'} » réglée dans Aitum Stream Suite")
    if do == "save_backtrack":
        live = [o for o in outs if o.get("active")]
        if not live:
            raise StreamError("le backtrack n'est pas lancé dans Aitum Stream Suite")
        for o in live:
            plugin_call(cfg, "suite", "save_backtrack", {"output": o["name"]})
        return
    on = do.startswith("start") or do.startswith("toggle") and not any(o.get("active") for o in outs)
    for o in outs:
        if bool(o.get("active")) != on:
            plugin_call(cfg, "suite", "start_output" if on else "stop_output", {"output": o["name"]})


def vertical_status(cfg):
    if ms_kind(cfg) != "suite":
        st = plugin_call(cfg, "vertical", "status")
        return {k: bool(st.get(k)) for k in ("streaming", "recording", "backtrack")}
    raw = _ms_raw(cfg)[1]
    act = lambda k: any(o.get("active") for o in raw if str(o.get("type") or "").lower() == k)  # noqa: E731
    return {"streaming": act("stream"), "recording": act("record"), "backtrack": act("backtrack")}


def vertical_scenes(cfg):
    if ms_kind(cfg) != "suite":
        sc = plugin_call(cfg, "vertical", "get_scenes").get("scenes") or []
    else:
        canvas = _suite_canvas(cfg)
        if not canvas:
            raise StreamError("aucun canevas vertical dans Aitum Stream Suite")
        sc = plugin_call(cfg, "suite", "get_scenes", {"canvas": canvas}).get("scenes") or []
    return [str(x["name"]) for x in sc if isinstance(x, dict) and x.get("name")]


def plugin_states(cfg):
    """États des boutons « multistream:… » et « vertical:… » (seulement si un bouton les utilise)."""
    wanted = {str(b.get("state") or "") for p in cfg.get("pages", []) for b in p.get("buttons", [])}
    out = {}
    if any(s.startswith("multistream:") for s in wanted):
        try:
            live = multistream_active(cfg)
            out["multistream"] = {**live, "*": any(live.values())}
        except StreamError:
            pass
    if any(s.startswith("vertical:") for s in wanted):
        try:
            out["vertical"] = vertical_status(cfg)
        except StreamError:
            pass
    return out


def plugins_info(cfg):
    """Pour l'éditeur : None = plugin absent ou OBS injoignable."""
    info = {}
    try:
        info["multistream"] = multistream_outputs(cfg)
    except StreamError:
        info["multistream"] = None
    try:
        info["vertical"] = vertical_scenes(cfg)
    except StreamError:
        info["vertical"] = None
    return info


def run_action(action, cfg):
    if not LICENCE.ok():  # boutons, minuteurs et réactions au live
        raise ValueError(LOCKED)
    t = action.get("type")
    if t == "stream":
        return stream_action(action, cfg)
    if t == "launch":
        launch(action)
    elif t == "url":
        webbrowser.open(action["url"])
    elif t == "hotkey":
        press_hotkey(action["keys"])
    elif t == "cmd":
        subprocess.Popen(action["command"], shell=True, cwd=action.get("cwd"))
    elif t == "obshotkey":  # raccourci d'OBS ou d'un plugin, déclenché par son nom (marche aussi si OBS est sur un autre PC)
        if current_app(cfg) != "obs":
            raise ValueError("les raccourcis OBS ne marchent qu'avec OBS Studio")
        data = {"hotkeyName": action["name"]}
        if action.get("context"):
            data["contextName"] = action["context"]
        return OBS.request("TriggerHotkeyByName", data)
    elif t == "multistream":  # plugin Aitum Multistream : une plateforme ("*" = toutes)
        multistream_action(action, cfg)
    elif t == "vertical":  # plugin Aitum Vertical (ou Aitum Stream Suite)
        vertical_action(action, cfg)
    elif t == "obs":  # requête OBS brute (avancé)
        return OBS.request(action["request"], action.get("data"))
    elif t == "streamlabs":  # appel Streamlabs brut (avancé)
        return SL.call(action["resource"], action["method"], action.get("args"))
    elif t == "twitch":  # action sur le chat / la chaîne Twitch (compte connecté dans ⚙️)
        return twitch_action(action, cfg)
    elif t == "hue":  # lampes Philips Hue (pont associé dans ⚙️)
        lamp_do(action)
    elif t == "alert":  # alerte à l'écran : la page d'OBS la récupère et l'affiche
        ALERTS.push(action)
    elif t == "alert_replay":  # rejoue la dernière alerte (OBS l'a ratée, source rechargée…)
        ALERTS.replay()
    elif t == "goal":  # objectif à l'écran : +1, valeur précise, remise à zéro
        GOALS.act(action)
    elif t == "tts":  # lecture à voix haute, jouée comme un son (PC ou OBS)
        text = voix.clean_text(action.get("message"), action.get("max") or 200)
        if text.strip():
            sound_action({"type": "sound", "do": "play", "file": VOICE.make(text, action.get("rate") or 0),
                          "volume": action.get("volume", 100)}, cfg)
    elif t == "sound":  # soundboard : joué par OBS ou par ce PC
        sound_action(action, cfg)
    elif t == "later":
        schedule(action, cfg)
    elif t == "cancel":
        cancel_timer(action.get("id"))
    elif t == "wait":
        time.sleep(float(action.get("ms", 500)) / 1000)
    elif t == "multi" and action.get("parallel"):  # toutes en même temps ; on attend la fin de chacune
        errors = []

        def one(n, step):
            try:
                run_action(step, cfg)
            except Exception as e:
                errors.append((n, e))
        threads = [threading.Thread(target=one, args=(n, st), daemon=True) for n, st in enumerate(action.get("steps", []), start=1)]
        for th in threads:
            th.start()
        for th in threads:
            th.join(120)
        if errors:
            raise ValueError(" · ".join(f"action n° {n} : {e}" for n, e in sorted(errors, key=lambda x: x[0])))
    elif t == "multi":
        for n, step in enumerate(action.get("steps", []), start=1):
            try:
                run_action(step, cfg)
            except Exception as e:  # on s'arrête là : la suite dépend souvent de ce qui a échoué
                raise ValueError(f"action n° {n} : {e}") from e
    else:
        raise ValueError(f"type d'action inconnu : {t}")
    return None


# --------------------------------------------------------------------------- #
#  État affiché sur le téléphone (live, enregistrement, scène, micros)
# --------------------------------------------------------------------------- #
def collect_mute_inputs(cfg):
    names = set()
    for page in cfg.get("pages", []):
        for b in page.get("buttons", []):
            st = b.get("state") or ""
            if st.startswith("muted:") or st.startswith("unmuted:"):
                names.add(st.split(":", 1)[1])
            if b.get("type") == "slider" and b.get("source"):
                names.add(b["source"])
    return sorted(names)


def slider_sources(cfg):
    return sorted({b["source"] for p in cfg.get("pages", []) for b in p.get("buttons", [])
                   if b.get("type") == "slider" and b.get("source")})


def lamps_of(target):
    """Lampes Tuya (LSC, Smart Life) ou Philips Hue, selon la cible."""
    return LSC if str(target or "").startswith("lsc:") else HUE


def lamp_do(action):
    """Commande de lampe. Une séquence joue en arrière-plan ; toute autre commande arrête celle en cours."""
    target = action.get("target") if action.get("do") != "scene" else None
    driver = lamps_of(target)
    if action.get("do") == "seq":
        return SEQ.play(driver, hue.clean(action))
    SEQ.cancel(driver.seq_members(hue.clean_target(target) if target else None))
    driver.do(action)


def hue_targets(cfg):
    """Lampes et pièces dont l'état est affiché (boutons allumés et curseurs)."""
    out = set()
    for p in cfg.get("pages", []):
        for b in p.get("buttons", []):
            st = str(b.get("state") or "")
            t = b.get("hue") if b.get("type") == "slider" else st[4:] if st.startswith("hue:") else None
            if t and hue.TARGET_RE.match(str(t)):
                out.add(str(t))
    return sorted(out)


def set_volume(cfg, source, pct):
    """pct = position du curseur 0-100, même courbe que le mixeur d'OBS (cubique)."""
    defl = max(0.0, min(100.0, float(pct))) / 100
    if current_app(cfg) == "obs":
        OBS.request("SetInputVolume", {"inputName": source, "inputVolumeMul": defl ** 3})
    else:
        SL.call(_sl_audio(source)["resourceId"], "setDeflection", [defl])


def _hms(s):
    s = max(0, int(s))
    return f"{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}"


def _elapsed(iso):
    """Secondes écoulées depuis un horodatage ISO (Streamlabs), ou None."""
    try:
        from datetime import datetime, timezone
        start = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
        if start.tzinfo is None:
            start = start.replace(tzinfo=timezone.utc)
        return max(0, int((datetime.now(timezone.utc) - start).total_seconds()))
    except (ValueError, TypeError):
        return None


# Durée du live selon l'HORLOGE (comme Twitch) : OBS calcule outputDuration à partir des images envoyées,
# qui prend du retard dès qu'il y a du lag. On note l'heure de début une fois, puis on compte en temps réel.
_LIVE_CLOCK = {"start": None, "dur": 0}


def _stream_secs(active, dur_ms):
    c, now = _LIVE_CLOCK, time.time()
    if not active:
        c.update(start=None, dur=0)
        return None
    dur_ms = float(dur_ms or 0)
    if c["start"] is None or dur_ms + 5000 < c["dur"]:  # nouveau live (ou serveur relancé pendant le live)
        c["start"] = now - dur_ms / 1000
        if dur_ms < 120000 and EVENTS:  # vrai début de live : tout le monde redevient « nouveau » dans le chat
            EVENTS.new_live()
    c["dur"] = dur_ms
    return int(now - c["start"])


_SL_SCENES = {"t": 0, "map": {}}


def live_channel(cfg):
    """Chaîne Twitch qui est en live : celle du chat (⚙️ › Chat Twitch), sinon "twitch" de config.json.
    Le compte connecté peut être un autre (ex. compte modérateur)."""
    ui = load_ui() or {}
    chans = [ui.get("channel")] + [p.get("ch") for c in ui.get("columns") or [] if isinstance(c, dict)
                                   for p in c.get("panels") or [] if isinstance(p, dict)] + [cfg.get("twitch")]
    return next((str(c) for c in chans if c), "")


def obs_stats():
    try:
        return OBS.request("GetStats")
    except StreamError:  # ne doit pas faire croire qu'OBS est déconnecté
        return {}


def get_state(cfg):
    app = current_app(cfg)
    state = {"app": "OBS" if app == "obs" else "Streamlabs", "obs": False, "muted": {}, "version": VERSION,
             "update": ONLINE.view()["version"]}
    with TIMERS_LOCK:
        state["timers"] = [{"id": k, "label": v[2], "left": max(0, round(v[1] - time.time()))}
                           for k, v in TIMERS.items()]
    if SOUNDS.playing or OBS_SOUNDS.playing:
        state["sounds"] = list({**SOUNDS.playing, **OBS_SOUNDS.playing})
    targets = hue_targets(cfg)
    if targets:
        mine = [t for t in targets if t.startswith("lsc:")]
        others = [t for t in targets if t not in mine]
        state["hue"] = HUE.state(others) if others else {"error": None, "items": {}}
        state["hue"]["items"].update(LSC.state(mine))
    try:
        if app == "obs":
            s = OBS.request("GetStreamStatus")
            r = OBS.request("GetRecordStatus")
            sc = OBS.request("GetCurrentProgramScene")
            rec_on = r.get("outputActive", False)
            state.update({
                "streaming": s.get("outputActive", False),
                "streamSecs": _stream_secs(s.get("outputActive"), s.get("outputDuration")),
                "recording": rec_on,
                # l'enregistrement peut être mis en pause : on garde la durée d'OBS (qui s'arrête pendant la pause)
                "recordSecs": int((r.get("outputDuration") or 0) / 1000) if rec_on else None,
                "recordPaused": bool(r.get("outputPaused")),
                "scene": sc.get("currentProgramSceneName") or sc.get("sceneName"),
            })
            for name in collect_mute_inputs(cfg):
                try:
                    state["muted"][name] = OBS.request("GetInputMute", {"inputName": name}).get("inputMuted")
                except StreamError:
                    state["muted"][name] = None
            state["visible"] = visible_states(cfg, state["scene"])
            state["plugins"] = plugin_states(cfg)
            state["scenes"] = obs_scene_names()
            state["health"] = HEALTH.update(s, rec_on, obs_stats)
            state["volumes"] = {}
            for name in slider_sources(cfg):
                try:
                    mul = OBS.request("GetInputVolume", {"inputName": name}).get("inputVolumeMul", 0)
                    state["volumes"][name] = round(max(0.0, mul) ** (1 / 3) * 100, 1)
                except StreamError:
                    state["volumes"][name] = None
        else:
            m = SL.call("StreamingService", "getModel") or {}
            streaming = m.get("streamingStatus") not in ("offline", None)
            recording = m.get("recordingStatus") not in ("offline", None)
            scene_id = SL.call("ScenesService", "activeSceneId")
            if scene_id not in _SL_SCENES["map"] or time.time() - _SL_SCENES["t"] > 30:
                scenes = SL.call("ScenesService", "getScenes") or []
                _SL_SCENES.update(t=time.time(), map={s.get("id"): s.get("name") for s in scenes})
            state.update({
                "streaming": streaming,
                "streamSecs": _elapsed(m.get("streamingStatusTime")) if streaming else None,
                "recording": recording,
                "recordSecs": _elapsed(m.get("recordingStatusTime")) if recording else None,
                "scene": _SL_SCENES["map"].get(scene_id),
                "scenes": [n for n in _SL_SCENES["map"].values() if n],
            })
            wanted = collect_mute_inputs(cfg)
            if wanted:
                audio = {a.get("name"): a for a in SL.call("AudioService", "getSources") or []}
                state["muted"] = {n: (audio.get(n) or {}).get("muted") for n in wanted}
                state["volumes"] = {}
                for n in slider_sources(cfg):
                    defl = ((audio.get(n) or {}).get("fader") or {}).get("deflection")
                    state["volumes"][n] = None if defl is None else round(defl * 100, 1)
        state["obs"] = True
    except StreamError as e:
        state["obsError"] = str(e)
    if state.get("streaming"):
        info = TWITCH.live_info(lambda: live_channel(cfg))
        if info:
            state["viewers"] = info["viewers"]
            state["viewersChannel"] = info["channel"]
            # Durée du live = celle de Twitch (comme le tableau de bord) : OBS peut compter plus longtemps,
            # par ex. après une reconnexion où Twitch repart de zéro.
            secs = _elapsed(info.get("started"))
            if secs is not None:
                state["streamSecs"] = secs
    elif TWITCH:
        TWITCH.live.update(info=None, t=0)  # live terminé : le prochain repartira de zéro
    for k in ("stream", "record"):
        if state.get(k + "Secs") is not None:
            state[k + "Time"] = _hms(state[k + "Secs"])
    return state


def describe(cfg):
    """Liste les scènes et sources audio, pour aider à remplir config.json."""
    try:
        if current_app(cfg) == "obs":
            scenes = [s["sceneName"] for s in OBS.request("GetSceneList").get("scenes", [])][::-1]
            audio = [i["inputName"] for i in OBS.request("GetInputList").get("inputs", [])]
        else:
            scenes = [s.get("name") for s in SL.call("ScenesService", "getScenes") or []]
            audio = [a.get("name") for a in SL.call("AudioService", "getSources") or []]
        return {"scenes": scenes, "audio": audio}
    except StreamError as e:
        return {"error": str(e)}


# --------------------------------------------------------------------------- #
#  Édition depuis l'interface web (ordre, ajout, modification des boutons)
#  + sauvegarde de la disposition de l'affichage (affichage.json)
# --------------------------------------------------------------------------- #
WRITE_LOCK = threading.Lock()
SOURCE_DO = ("toggle_source", "show_source", "hide_source")
STREAM_DO = SOURCE_DO + ("toggle_stream", "start_stream", "stop_stream", "toggle_record", "start_record", "stop_record",
             "save_replay", "start_replay", "stop_replay", "scene", "toggle_mute", "mute", "unmute")
STATE_RE = re.compile(r"^(streaming|recording|(scene|muted|unmuted):.{1,100}|hue:(light|group):\d{1,6}|hue:lsc:[A-Za-z0-9]{3,40}(-tige|-base)?|sound:.{1,80}|timer:[\w-]{1,40}"
                      r"|visible:[^\t]{0,100}\t[^\t]{1,100}|multistream:[^\t]{1,100}|vertical:(streaming|recording|backtrack))$")
COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


def _atomic_write(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    os.replace(tmp, path)


def load_ui():
    try:
        with open(UI_PATH, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def save_ui(ui):
    if not isinstance(ui, dict):
        raise ValueError("réglages d'affichage invalides")
    with WRITE_LOCK:
        _atomic_write(UI_PATH, ui)


def edit_config(mutator):
    """Relit config.json, applique la modification, garde une copie de l'ancienne version et réécrit."""
    with WRITE_LOCK:
        with open(CONFIG_PATH, encoding="utf-8") as f:
            data = json.load(f)
        mutator(data)
        shutil.copyfile(CONFIG_PATH, BACKUP_PATH)
        _atomic_write(CONFIG_PATH, data)


def _text(value, limit=80):
    return str(value if value is not None else "").strip()[:limit]


def _required(value, what, limit=200):
    v = _text(value, limit)
    if not v:
        raise ValueError(f"il manque {what}")
    return v


MAX_STEPS = 20


TIMER_ID = re.compile(r"^[\w-]{1,40}$")
MAX_TIMER = 12 * 3600 * 1000


def _kept(root, where):
    """Étape d'origine à conserver. where = son chemin dans l'action d'origine (« 1/0 »), "" = l'action elle-même."""
    node = root
    for p in str(where).split("/") if where != "" else []:
        steps = node.get("steps") if isinstance(node, dict) else None
        if not re.match(r"^\d{1,2}$", p) or not isinstance(steps, list) or int(p) >= len(steps):
            node = None
            break
        node = steps[int(p)]
    if not isinstance(where, str) or not isinstance(node, dict) or node.get("type") == "multi" and where == "":
        raise ValueError("action introuvable, rouvre l'éditeur")
    return copy.deepcopy(node)


def clean_steps(steps, local, root, in_timer=False):
    """Liste d'actions d'un bouton ou d'un minuteur. Une étape que le navigateur ne peut pas modifier (requête OBS brute,
    programme vu depuis un téléphone…) revient sous la forme {"type": "advanced", "keep": chemin} : on la reprend telle quelle."""
    if not isinstance(steps, list) or not steps:
        raise ValueError("ajoute au moins une action")
    if len(steps) > MAX_STEPS:
        raise ValueError(f"{MAX_STEPS} actions maximum à la suite")
    out = []
    for n, st in enumerate(steps, start=1):
        try:
            t = st.get("type") if isinstance(st, dict) else None
            if not t or t == "multi" or t == "later" and in_timer:
                raise ValueError("action invalide")
            if t == "advanced":
                out.append(_kept(root, st.get("keep")))
            elif t == "wait":
                ms = int(float(st.get("ms") or 0))
                if not 1 <= ms <= 60000:
                    raise ValueError("la pause doit durer entre 0,001 et 60 secondes")
                out.append({"type": "wait", "ms": ms})
            else:
                out.append(clean_action(st, local, root))
        except (ValueError, TypeError, OverflowError) as e:
            raise ValueError(f"action n° {n} : {e}") from e
    return out


def _known_id(old, tid):
    """Nom de minuteur écrit à la main dans config.json (espaces, etc.) : gardé tel quel."""
    return bool(old and tid and f'"id": {json.dumps(tid, ensure_ascii=False)}' in json.dumps(old, ensure_ascii=False))


def clean_timer(a, local, root):
    try:
        ms = int(float(a.get("ms") or 0))
    except (ValueError, TypeError, OverflowError):
        ms = 0
    if not 1000 <= ms <= MAX_TIMER:
        raise ValueError("le minuteur doit durer entre 1 seconde et 12 heures")
    tid = str(a.get("id") or "")
    out = {"type": "later", "id": tid if TIMER_ID.match(tid) or _known_id(root, tid) else "m" + secrets.token_hex(4),
           "label": _required(a.get("label"), "le nom du minuteur", 30), "ms": ms}
    if _text(a.get("si_scene"), 100):
        out["si_scene"] = _text(a.get("si_scene"), 100)
    try:
        out["steps"] = clean_steps(a.get("steps"), local, root, True)
    except ValueError as e:
        raise ValueError(f"minuteur « {out['label']} », {e}") from e
    return out


def clean_action(a, local, old=None):
    """Seules ces actions peuvent être créées depuis le navigateur. Les programmes et commandes
    uniquement depuis le PC lui-même ; le reste (requêtes brutes…) se fait dans config.json. old = action d'origine."""
    if not isinstance(a, dict):
        raise ValueError("action invalide")
    t = a.get("type")
    if t == "alert":
        return ALERTS.clean(a, SOUNDS.path)
    if t == "alert_replay":
        return {"type": "alert_replay"}
    if t == "goal":
        return objectifs.clean_action(a)
    if t == "tts":
        return voix.clean_action(a)
    if t == "multi":
        out = {"type": "multi", "steps": clean_steps(a.get("steps"), local, old)}
        if a.get("parallel"):
            out["parallel"] = True
        return out
    if t == "later":
        return clean_timer(a, local, old)
    if t == "cancel":
        tid = str(a.get("id") or "")
        if tid and not (TIMER_ID.match(tid) or _known_id(old, tid)):
            raise ValueError("minuteur inconnu")
        return {"type": "cancel", "id": tid} if tid else {"type": "cancel"}
    if t == "sound":
        return sons.clean(a, SOUNDS_DIR)
    if t == "stream":
        do = a.get("do")
        if do not in STREAM_DO:
            raise ValueError("action de stream inconnue")
        out = {"type": "stream", "do": do}
        if do == "scene":
            out["scene"] = _required(a.get("scene"), "le nom de la scène")
        if do in ("toggle_mute", "mute", "unmute"):
            out["source"] = _required(a.get("source"), "le nom de la source audio")
        if do in SOURCE_DO:
            out["source"] = _required(a.get("source"), "le nom de la source à afficher ou masquer", 100)
            if _text(a.get("scene"), 100):
                out["scene"] = _text(a.get("scene"), 100)
        return out
    if t == "hotkey":
        keys = [k.strip().lower() for k in str(a.get("keys", "")).split("+") if k.strip()]
        if not keys or len(keys) > 5:
            raise ValueError("raccourci clavier invalide (ex. ctrl+shift+f13)")
        for k in keys:
            if not (k in VK or (len(k) == 1 and k.isascii() and k.isalnum())):
                raise ValueError(f"touche inconnue : {k}")
        return {"type": "hotkey", "keys": "+".join(keys)}
    if t == "multistream":
        if a.get("do") not in MULTI_DO:
            raise ValueError("action Multistream inconnue")
        name = _required(a.get("name"), "la plateforme", 100)
        if any(ord(ch) < 32 for ch in name):
            raise ValueError("nom de plateforme invalide")
        return {"type": "multistream", "do": a["do"], "name": name}
    if t == "vertical":
        if a.get("do") not in VERTICAL_DO:
            raise ValueError("action Aitum Vertical inconnue")
        out = {"type": "vertical", "do": a["do"]}
        if a["do"] == "scene":
            out["scene"] = _required(a.get("scene"), "la scène verticale", 100)
        return out
    if t == "obshotkey":
        name = _required(a.get("name"), "le raccourci OBS", 200)
        if any(ord(ch) < 32 for ch in name):
            raise ValueError("nom de raccourci invalide")
        out = {"type": "obshotkey", "name": name}
        if _text(a.get("context"), 100):
            out["context"] = _text(a.get("context"), 100)
        return out
    if t == "url":
        url = _required(a.get("url"), "le lien", 500)
        if not re.match(r"^https?://", url, re.I):
            raise ValueError("le lien doit commencer par http:// ou https://")
        return {"type": "url", "url": url}
    if t == "twitch":
        do = a.get("do")
        if do not in TWITCH_DO:
            raise ValueError("action Twitch inconnue")
        out = {"type": "twitch", "do": do}
        if do in ("say", "announce"):
            out["message"] = _required(a.get("message"), "le message", 500)
        if do == "raid":
            out["user"] = _required(a.get("user"), "la chaîne à raid", 30).lstrip("#@").lower()
            if not twitch.LOGIN_RE.match(out["user"]):
                raise ValueError("nom de chaîne Twitch invalide")
        if do == "commercial":
            out["length"] = int(a.get("length") or 30)
            if out["length"] not in (30, 60, 90, 120, 150, 180):
                raise ValueError("durée de pub invalide")
        if do == "marker" and _text(a.get("description"), 140):
            out["description"] = _text(a.get("description"), 140)
        if do == "clip" and a.get("share"):
            out["share"] = True
        if do in ("poll", "prediction"):
            many = "choices" if do == "poll" else "outcomes"
            out["title"] = _required(a.get("title"), "la question", 60 if do == "poll" else 45)
            items = [_text(c, 25) for c in (a.get(many) or []) if _text(c, 25)] if isinstance(a.get(many), list) else []
            if not 2 <= len(items) <= (5 if do == "poll" else 10):
                raise ValueError("il faut de 2 à 5 choix" if do == "poll" else "il faut de 2 à 10 réponses")
            out[many] = items
            key, lo, hi = ("duration", 15, 1800) if do == "poll" else ("window", 30, 1800)
            out[key] = int(a.get(key) or 120)
            if not lo <= out[key] <= hi:
                raise ValueError("durée invalide")
        return out
    if t == "hue":
        return hue.clean(a)
    if t in ("launch", "cmd"):
        if not local:
            raise ValueError("lancer un programme ou une commande se configure uniquement depuis le PC du serveur")
        if t == "cmd":
            return {"type": "cmd", "command": _required(a.get("command"), "la commande", 1000)}
        out = {"type": "launch", "path": _required(a.get("path"), "le chemin du programme", 500)}
        args = a.get("args") or []
        if isinstance(args, str):
            args = [x[1:-1] if len(x) > 1 and x[0] == x[-1] == '"' else x for x in shlex.split(args, posix=False)]
        if args:
            out["args"] = [str(x) for x in args][:30]
        if _text(a.get("cwd"), 500):
            out["cwd"] = _text(a.get("cwd"), 500)
        return out
    raise ValueError("ce type d'action se configure uniquement dans config.json")


def build_button(old, data, local):
    if not isinstance(data, dict):
        raise ValueError("bouton invalide")
    b = dict(old or {})
    for k, n in (("label", 40), ("icon", 16)):
        if k in data:
            b[k] = _text(data[k], n)
    if "color" in data:
        if COLOR_RE.match(str(data["color"])):
            b["color"] = data["color"]
        else:
            b.pop("color", None)
    if "w" in data:  # largeur sur la grille : 0 = toute la ligne, 1-4 cases (curseur : 0 par défaut, bouton : 1)
        try:
            w = max(0, min(4, int(data["w"])))
        except (ValueError, TypeError):
            w = None
        slider = data.get("kind") in ("slider", "hue")
        if w is None or w == (0 if slider else 1):
            b.pop("w", None)
        else:
            b["w"] = w
    if data.get("kind") == "slider":
        b["type"] = "slider"
        b["source"] = _required(data.get("source"), "le nom de la source audio")
        for k in ("action", "state", "confirm", "hue"):
            b.pop(k, None)
        return b
    if data.get("kind") == "hue":  # curseur de luminosité d'une lampe ou d'une pièce Hue
        b["type"] = "slider"
        b["hue"] = hue.clean_target(data.get("hue"))
        for k in ("action", "state", "confirm", "source"):
            b.pop(k, None)
        return b
    if b.get("type") == "slider":
        for k in ("type", "source", "hue"):
            b.pop(k, None)
    if data.get("action") is not None:
        b["action"] = clean_action(data["action"], local, (old or {}).get("action"))
    elif not b.get("action"):
        raise ValueError("choisis une action pour ce bouton")
    if "confirm" in data:
        if data["confirm"]:
            b["confirm"] = True
        else:
            b.pop("confirm", None)
    if "state" in data:
        st = _text(data["state"], 220)
        if st and STATE_RE.match(st):
            b["state"] = st
        else:
            b.pop("state", None)
    return b


def build_event(old, data, local):
    """Réaction au live : mêmes règles que les boutons pour l'action."""
    if not isinstance(data, dict) or data.get("event") not in evenements.TYPES:
        raise ValueError("choisis ce qui déclenche la réaction")
    r = {"event": data["event"], "label": _text(data.get("label"), 40), "on": (old or {}).get("on", True) is not False}
    if r["event"] in evenements.HELLO:
        try:
            r["pause"] = int(float(data.get("pause") if data.get("pause") not in (None, "") else evenements.PAUSE))
        except (TypeError, ValueError, OverflowError):
            r["pause"] = -1
        if not 0 <= r["pause"] <= 86400:
            raise ValueError("la pause doit être entre 0 et 86 400 secondes")
        if r["event"] == "hello" and data.get("nouveaux"):
            r["nouveaux"] = True
        for key, what in (("pseudos", "pseudos choisis"), ("ignore", "pseudos à ignorer")):
            names = [x.strip().lstrip("@") for x in str(data.get(key) or "").split(",") if x.strip()]
            if any(len(x) > 60 or any(ord(c) < 32 for c in x) for x in names) or len(names) > 50:
                raise ValueError(f"{what} : 50 maximum, séparés par des virgules")
            if names:
                r[key] = ", ".join(names)
    if r["event"] in evenements.COUNTED:
        try:
            r["min"] = int(float(data.get("min") or 1))
        except (TypeError, ValueError, OverflowError):
            r["min"] = 0
        if not 1 <= r["min"] <= 1000000:
            raise ValueError("la quantité minimum doit être entre 1 et 1 000 000")
    if r["event"] in ("sub", "allsub"):
        subs = [x for x in evenements.SUBS if x in (data.get("subs") or [])]
        if subs and len(subs) < len(evenements.SUBS):
            r["subs"] = subs
    if r["event"] == "raid" and data.get("shoutout"):
        r["shoutout"] = True
    if r["event"] == "points" and _text(data.get("reward"), 60):
        r["reward"] = _text(data.get("reward"), 60)
    chat = str(data.get("chat") or "").strip()[:500]
    if chat and r["event"] in evenements.TW_ALL:
        if chat.startswith(("/", ".")):
            raise ValueError("le message ne peut pas commencer par / ou . (ce serait une commande du chat)")
        r["chat"] = chat
    if isinstance(data.get("action"), dict) and data["action"].get("type") == "none":
        if not r.get("chat") and not r.get("shoutout"):
            raise ValueError("choisis une action, ou écris un message pour le chat")
    elif data.get("action") is not None:
        r["action"] = clean_action(data["action"], local, (old or {}).get("action"))
    elif (old or {}).get("action"):
        r["action"] = old["action"]
    elif not r.get("chat"):
        raise ValueError("choisis une action")
    return r


def apply_event(cfg, req, local):
    if not isinstance(cfg.get("evenements"), list):
        cfg["evenements"] = []
    lst, op = cfg["evenements"], req.get("op")
    if op == "eventAdd":
        if len(lst) >= evenements.MAX_RULES:
            raise ValueError(f"{evenements.MAX_RULES} réactions maximum")
        lst.append(build_event(None, req.get("event"), local))
        return
    if op == "eventAddMany":  # assistant des réactions : plusieurs paliers d'un coup (100, 500, 1000 bits…)
        data = req.get("events")
        if not isinstance(data, list) or not 1 <= len(data) <= evenements.MAX_RULES:
            raise ValueError("aucune réaction à créer")
        if len(lst) + len(data) > evenements.MAX_RULES:
            raise ValueError(f"{evenements.MAX_RULES} réactions maximum (tu en as déjà {len(lst)})")
        lst.extend([build_event(None, e, local) for e in data])
        return
    i = req.get("index")
    if not isinstance(i, int) or not 0 <= i < len(lst) or not isinstance(lst[i], dict):
        raise ValueError("réaction introuvable, recharge la page")
    if op == "eventUpdate":
        lst[i] = build_event(lst[i], req.get("event"), local)
    elif op == "eventToggle":
        lst[i]["on"] = bool(req.get("on"))
    elif op == "eventDelete":
        lst.pop(i)
    else:
        raise ValueError(f"opération inconnue : {op}")


def apply_auto(cfg, req):
    if not isinstance(cfg.get("messages_auto"), list):
        cfg["messages_auto"] = []
    lst, op = cfg["messages_auto"], req.get("op")
    if op == "autoAdd":
        if len(lst) >= messages_auto.MAX_RULES:
            raise ValueError(f"{messages_auto.MAX_RULES} messages automatiques maximum")
        lst.append(messages_auto.clean(req.get("auto")))
        return
    i = req.get("index")
    if not isinstance(i, int) or not 0 <= i < len(lst) or not isinstance(lst[i], dict):
        raise ValueError("message automatique introuvable, recharge la page")
    if op == "autoUpdate":
        lst[i] = messages_auto.clean(req.get("auto"), lst[i])
    elif op == "autoToggle":
        lst[i]["on"] = bool(req.get("on"))
    elif op == "autoDelete":
        lst.pop(i)
    else:
        raise ValueError(f"opération inconnue : {op}")


def is_live(cfg):
    """En live ? (pour les messages automatiques, même page fermée)"""
    try:
        if current_app(cfg) == "obs":
            return bool(OBS.request("GetStreamStatus").get("outputActive"))
        return (SL.call("StreamingService", "getModel") or {}).get("streamingStatus") not in ("offline", None)
    except StreamError:
        return False


def live_state():
    """Pour le résumé de fin de live : True / False, None si OBS ou Streamlabs ne répond pas (on ne conclut rien)."""
    cfg = CONFIG.get()
    try:
        if current_app(cfg) == "obs":
            return bool(OBS.request("GetStreamStatus").get("outputActive"))
        return (SL.call("StreamingService", "getModel") or {}).get("streamingStatus") not in ("offline", None)
    except StreamError:
        return None


def viewers_now():
    try:
        info = TWITCH.live_info(lambda: live_channel(CONFIG.get())) if TWITCH else None
        return int(info["viewers"]) if info and info.get("viewers") is not None else None
    except Exception:  # noqa: BLE001
        return None


def chat_ready():
    """None si on peut écrire dans le chat, sinon la raison (affichée dans ⚙️)."""
    if not (TWITCH.data or {}).get("login"):
        return "connecte ton compte Twitch dans ⚙️ pour envoyer les messages"
    if not live_channel(CONFIG.get()):
        return "indique ta chaîne Twitch dans ⚙️ › Personnalisation › Chat"
    return None


def chat_say(message):
    cfg = CONFIG.get()
    twitch_action({"type": "twitch", "do": "say", "message": message, "channel": live_channel(cfg)}, cfg)


def apply_edit(cfg, req, local):
    pages = cfg.setdefault("pages", [])
    op = req.get("op")
    if str(op).startswith("event"):
        return apply_event(cfg, req, local)
    if str(op).startswith("auto"):
        return apply_auto(cfg, req)

    def page(i):
        try:
            return pages[int(i)]
        except (ValueError, TypeError, IndexError):
            raise ValueError("page introuvable")

    def buttons(i):
        return page(i).setdefault("buttons", [])

    def index(lst, i):
        try:
            i = int(i)
            if not 0 <= i < len(lst):
                raise IndexError
            return i
        except (ValueError, TypeError, IndexError):
            raise ValueError("bouton introuvable (la configuration a peut-être changé, recharge la page)")

    if op == "add":
        lst = buttons(req.get("page"))
        b = build_button(None, req.get("button"), local)
        pos = req.get("to")
        lst.insert(len(lst) if pos is None else max(0, min(len(lst), int(pos))), b)
    elif op == "update":
        lst = buttons(req.get("page"))
        i = index(lst, req.get("index"))
        lst[i] = build_button(lst[i], req.get("button"), local)
    elif op == "delete":
        lst = buttons(req.get("page"))
        lst.pop(index(lst, req.get("index")))
    elif op == "resize":  # poignée ⟷ du mode édition : largeur sur la grille seulement
        lst = buttons(req.get("page"))
        b = lst[index(lst, req.get("index"))]
        try:
            w = max(0, min(4, int(req.get("w"))))
        except (ValueError, TypeError):
            raise ValueError("largeur invalide")
        if w == (0 if b.get("type") == "slider" else 1):
            b.pop("w", None)
        else:
            b["w"] = w
    elif op == "copy":  # copie exacte, y compris les actions avancées ; juste après l'original si c'est la même page
        src = buttons(req.get("page"))
        i = index(src, req.get("index"))
        dst = buttons(req.get("toPage", req.get("page")))
        dst.insert(i + 1 if dst is src else len(dst), copy.deepcopy(src[i]))
    elif op == "move":
        src = buttons(req.get("page"))
        b = src.pop(index(src, req.get("index")))
        dst = buttons(req.get("toPage", req.get("page")))
        to = req.get("to")
        dst.insert(len(dst) if to is None else max(0, min(len(dst), int(to))), b)
    elif op == "addPage":
        pages.append({"name": _required(req.get("name"), "le nom de la page", 30), "buttons": []})
    elif op == "addMany":  # page toute prête (newPage) ou boutons des nouvelles scènes (page) : mêmes règles qu'un ajout
        data = req.get("buttons")
        if not isinstance(data, list) or not 1 <= len(data) <= 40:
            raise ValueError("entre 1 et 40 boutons")
        btns = [build_button(None, b, local) for b in data]
        if req.get("newPage") is not None:
            pages.append({"name": _required(req.get("newPage"), "le nom de la page", 30), "buttons": btns})
        else:
            buttons(req.get("page")).extend(btns)
    elif op == "soundPage":  # page avec un bouton par son inclus
        names = [os.path.splitext(n)[0] for n in SOUNDS.included()]
        if not names:
            raise ValueError("aucun son inclus")
        order = list(sons.LOOK)
        names.sort(key=lambda n: order.index(n) if n in order else 99)
        btns = [{"label": sons.SHORT.get(n, n), "icon": sons.LOOK.get(n, ("🎵", ""))[0], "color": sons.LOOK.get(n, ("", "#0090ff"))[1],
                 "state": f"sound:{n}.wav", "action": {"type": "sound", "do": "play", "file": n + ".wav", "volume": 100}} for n in names]
        btns.append({"label": "Stop", "icon": "⏹️", "color": "#e5484d", "action": {"type": "sound", "do": "stop"}})
        pages.append({"name": "Sons", "buttons": btns})
    elif op == "renamePage":
        page(req.get("page"))["name"] = _required(req.get("name"), "le nom de la page", 30)
    elif op == "deletePage":
        if len(pages) < 2:
            raise ValueError("il faut garder au moins une page")
        pages.pop(pages.index(page(req.get("page"))))
    else:
        raise ValueError(f"opération inconnue : {op}")


def public_config(cfg):
    """Ce que voit le navigateur : pages et boutons SANS les actions."""
    pages = [{
        "name": p.get("name", f"Page {i + 1}"),
        "buttons": [{k: b.get(k) for k in ("type", "label", "icon", "color", "state", "confirm", "source", "hue", "w")}
                    for b in p.get("buttons", [])],
    } for i, p in enumerate(cfg.get("pages", []))]
    return {"columns": cfg.get("columns", 4), "title": cfg.get("title", "Stream Deck"),
            "twitch": str(cfg.get("twitch") or "").strip().lstrip("#").lower(), "youtube": str(cfg.get("youtube") or ""),
            "pages": pages, "ui": load_ui(), "setup": bool(cfg.get("premier_lancement")),
            "version": VERSION, "number": NUMBER, "update": ONLINE.view(), "repo": maj.REPO, "notes": NOTES}


SCENE_ICONS = [(r"jeu|game|gaming|play", "🎮"), (r"chat|tchat|discu|talk|just", "💬"), (r"pause|brb|back|afk", "☕"),
               (r"d[ée]but|start|intro|bient", "🎬"), (r"fin|end|outro|bye", "🏁"), (r"art|dessin|draw", "🎨"),
               (r"cam|face", "📷"), (r"music|musique", "🎵")]


def _scene_icon(name):
    for pat, icon in SCENE_ICONS:
        if re.search(pat, name, re.I):
            return icon
    return "🎬"


def _rename_sources(o, ren):
    """Remplace les noms de sources de la config de départ par ceux trouvés dans OBS."""
    if isinstance(o, list):
        for x in o:
            _rename_sources(x, ren)
    elif isinstance(o, dict):
        if o.get("source") in ren:
            o["source"] = ren[o["source"]]
        st = o.get("state")
        if isinstance(st, str):
            for pre in ("muted:", "unmuted:"):
                if st.startswith(pre) and st[len(pre):] in ren:
                    o["state"] = pre + ren[st[len(pre):]]
        for v in o.values():
            _rename_sources(v, ren)


def apply_setup(cfg, req):
    """Assistant du premier lancement : adapte les boutons de départ aux scènes et sources de la personne."""
    if req.get("skip"):
        cfg.pop("premier_lancement", None)
        return
    names = lambda v, n: [_required(x, "un nom", 100) for x in (v or [])][:n]
    scenes, extra = names(req.get("scenes"), 12), names(req.get("extra_audio"), 8)
    mic, desk, ending = (_text(req.get(k), 100) for k in ("mic", "desk", "ending"))
    pages = cfg.get("pages") or []
    if not pages:
        raise ValueError("aucune page de boutons")
    ren = {k: v for k, v in (("Mic/Aux", mic), ("Audio du bureau", desk)) if v}
    _rename_sources(pages, ren)
    # Boutons de scène : on remplace ceux de la config de départ par les vraies scènes
    first = pages[0].setdefault("buttons", [])
    is_scene = lambda b: (b.get("action") or {}).get("type") == "stream" and (b.get("action") or {}).get("do") == "scene"
    pos = next((i for i, b in enumerate(first) if is_scene(b)), len(first))
    first[:] = [b for b in first if not is_scene(b)]
    pos = min(pos, len(first))
    new = [{"label": s[:40], "icon": _scene_icon(s), "color": "#0090ff", "state": "scene:" + s,
            "action": {"type": "stream", "do": "scene", "scene": s}} for s in scenes]
    first[pos:pos] = new
    # Bouton « Ending » (scène de fin puis arrêt du live) : adapté ou retiré
    for p in pages:
        keep = []
        for b in p.get("buttons", []):
            a = b.get("action") or {}
            steps = a.get("steps") or []
            if a.get("type") == "multi" and any(s.get("type") == "later" and s.get("si_scene") for s in steps):
                if not ending:
                    continue
                for s in steps:
                    if s.get("type") == "stream" and s.get("do") == "scene":
                        s["scene"] = ending
                    if s.get("type") == "later" and s.get("si_scene"):
                        s["si_scene"] = ending
                b["state"] = "scene:" + ending
            elif a.get("type") == "cancel" and not ending:
                continue
            keep.append(b)
        p["buttons"] = keep
    # Autres pistes audio : un curseur de volume chacune, sur la page « Audio »
    audio = next((p for p in pages if re.search(r"audio|son", p.get("name", ""), re.I)), pages[min(1, len(pages) - 1)])
    have = {b.get("source") for b in audio.get("buttons", []) if b.get("type") == "slider"}
    sliders = [{"type": "slider", "label": s[:40], "icon": "🔊", "color": "#8e4ec6", "source": s} for s in extra if s not in have]
    last = max((i for i, b in enumerate(audio.get("buttons", [])) if b.get("type") == "slider"), default=-1)
    audio.setdefault("buttons", [])[last + 1:last + 1] = sliders
    cfg.pop("premier_lancement", None)


def edit_view(b, local):
    """Détail d'un bouton pour l'éditeur. Programmes et commandes : visibles uniquement depuis le PC."""
    v = {k: b.get(k) for k in ("label", "icon", "color", "state", "confirm", "source", "hue", "w")}
    if b.get("type") == "slider":
        v["kind"] = "hue" if b.get("hue") else "slider"
        return v
    v["kind"] = "button"
    v["action"] = action_view(b.get("action") or {}, local)
    return v


def action_view(a, local, path=""):
    """Action telle que l'éditeur la voit ; "advanced" = conservée mais pas modifiable d'ici."""
    t = a.get("type")
    if t == "stream" and a.get("do") in STREAM_DO:
        return {"type": "stream", "do": a.get("do"), "scene": a.get("scene"), "source": a.get("source")}
    if t == "hotkey":
        keys = a.get("keys")
        return {"type": "hotkey", "keys": "+".join(keys) if isinstance(keys, list) else keys}
    if t == "url":
        return {"type": "url", "url": a.get("url")}
    if t == "obshotkey":
        return {"type": "obshotkey", "name": a.get("name") or "", "context": a.get("context") or ""}
    if t == "multistream" and a.get("do") in MULTI_DO:
        return {"type": "multistream", "do": a["do"], "name": a.get("name") or ""}
    if t == "vertical" and a.get("do") in VERTICAL_DO:
        return {"type": "vertical", "do": a["do"], "scene": a.get("scene") or ""}
    if t == "twitch" and a.get("do") in TWITCH_DO:
        return {k: a.get(k) for k in ("type", "do", "message", "user", "length", "description", "share", "title", "choices",
                                      "duration", "outcomes", "window")}
    if t == "hue" and a.get("do") in hue.DO:
        return {k: a.get(k) for k in ("type", "do", "target", "scene", "color", "white", "bri", "colors", "ms", "secs")}
    if t == "alert":
        return alertes.view(a)
    if t == "alert_replay":
        return {"type": "alert_replay"}
    if t == "goal":
        return {k: a.get(k) for k in ("type", "id", "do", "n")}
    if t == "tts":
        return {k: a.get(k) for k in ("type", "message", "rate", "volume", "max")}
    if t == "sound":
        return {"type": "sound", "do": "stop"} if a.get("do") == "stop" else {
            "type": "sound", "do": "play", "file": a.get("file"), "volume": a.get("volume", 100)}
    if t == "launch" and local:
        args = a.get("args") or []
        return {"type": "launch", "path": a.get("path"), "cwd": a.get("cwd"),
                "args": " ".join(f'"{x}"' if " " in str(x) else str(x) for x in args)}
    if t == "cmd" and local:
        return {"type": "cmd", "command": a.get("command")}
    if t == "wait":
        return {"type": "wait", "ms": a.get("ms", 500)}
    if t == "cancel":
        return {"type": "cancel", "id": a.get("id") or ""}
    if t in ("multi", "later") and isinstance(a.get("steps"), list) and all(isinstance(x, dict) for x in a["steps"]):
        steps = []
        for i, st in enumerate(a["steps"]):
            where = f"{path}/{i}" if path else str(i)
            inner = st.get("type") == "multi" or st.get("type") == "later" and t == "later"  # imbrication : conservée telle quelle
            x = {"type": "advanced", "kind": st["type"]} if inner else action_view(st, local, where)
            if x["type"] == "advanced":
                x["keep"] = where
            steps.append(x)
        if t == "multi":
            return {"type": "multi", "steps": steps, "parallel": bool(a.get("parallel"))}
        return {"type": "later", "id": a.get("id") or "minuteur", "label": a.get("label") or a.get("id") or "", "ms": a.get("ms", 0),
                "si_scene": a.get("si_scene") or "", "steps": steps}
    return {"type": "advanced", "kind": t or "?"}


HOST_RE = re.compile(r"^[A-Za-z0-9.\-:\[\]]{1,253}$")


def connection_view(cfg, local):
    """Paramètres de connexion pour le navigateur. Les mots de passe ne sont JAMAIS renvoyés."""
    obs, sl = cfg.get("obs", {}), cfg.get("streamlabs", {})
    return {"logiciel": current_app(cfg), "local": local,
            "obs": {"host": obs.get("host", "127.0.0.1"), "port": int(obs.get("port", 4455)),
                    "hasPassword": bool(obs.get("password"))},
            "streamlabs": {"host": sl.get("host", "127.0.0.1"), "port": int(sl.get("port", 59650)),
                           "hasToken": bool(sl.get("token"))}}


def apply_connection(cfg, req, local):
    """Met à jour logiciel + hôte/port/mot de passe. Un secret absent de la requête reste inchangé.
    Depuis un autre appareil que le PC du serveur, changer l'adresse oblige à retaper le secret :
    sinon quelqu'un pourrait rediriger le serveur vers sa machine pour récupérer l'empreinte du mot de passe."""
    if req.get("logiciel") in ("obs", "streamlabs"):
        cfg["logiciel"] = req["logiciel"]
    for key, secret, dflt in (("obs", "password", 4455), ("streamlabs", "token", 59650)):
        new = req.get(key)
        if not isinstance(new, dict):
            continue
        cur = cfg.setdefault(key, {})
        host = _text(new.get("host", cur.get("host", "127.0.0.1")), 253)
        if not HOST_RE.match(host):
            raise ValueError(f"adresse {key.upper() if key == 'obs' else 'Streamlabs'} invalide : {host}")
        try:
            port = int(new.get("port", cur.get("port", dflt)))
            if not 1 <= port <= 65535:
                raise ValueError
        except (TypeError, ValueError):
            raise ValueError("le port doit être un nombre entre 1 et 65535")
        moved = (host, port) != (cur.get("host", "127.0.0.1"), int(cur.get("port", dflt)))
        given = isinstance(new.get(secret), str)
        if moved and not local and not given and cur.get(secret):
            raise ValueError("depuis un autre appareil que le PC, retape le mot de passe pour changer l'adresse ou le port")
        cur["host"], cur["port"] = host, port
        if given:
            cur[secret] = new[secret][:200]


def event_view(r, local):
    return {"event": r.get("event"), "min": r.get("min") or 1, "label": r.get("label") or "", "on": r.get("on", True) is not False,
            "pause": r.get("pause", evenements.PAUSE), "nouveaux": bool(r.get("nouveaux")), "ignore": r.get("ignore") or "",
            "pseudos": r.get("pseudos") or "", "chat": r.get("chat") or "", "subs": r.get("subs") or list(evenements.SUBS),
            "reward": r.get("reward") or "", "shoutout": bool(r.get("shoutout")),
            "action": action_view(r["action"], local) if isinstance(r.get("action"), dict) else {"type": "none"}}


def edit_info(cfg, local):
    lst = cfg.get("evenements")
    return {"local": local,
            "events": [event_view(r if isinstance(r, dict) else {}, local) for r in (lst if isinstance(lst, list) else [])],
            "autos": [messages_auto.view(r) for r in AUTO.rules()] if AUTO else [],
            "pages": [[edit_view(b, local) for b in p.get("buttons", [])] for p in cfg.get("pages", [])]}


# --------------------------------------------------------------------------- #
#  Serveur HTTP
# --------------------------------------------------------------------------- #
CONFIG = None
MIME = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
        ".css": "text/css; charset=utf-8", ".json": "application/json",
        ".png": "image/png", ".svg": "image/svg+xml", ".ico": "image/x-icon"}


def sound_output(cfg):
    """Où sortent les sons du soundboard, et les pistes du live et de la VOD dans OBS."""
    s = sons_obs.settings(cfg)
    out = {"mode": s["sortie"], "tracks": s["pistes"], "volume": s["volume"], "both": s["pc_aussi"],
           "app": current_app(cfg), "problem": OBS_SOUNDS.problem}
    if out["app"] == "obs":
        try:
            out["installed"] = OBS_SOUNDS.installed()
            out.update(OBS_SOUNDS.profile())
        except StreamError as e:
            out["error"] = str(e)
    return out


def save_sound_output(req):
    cfg = CONFIG.get()
    s = sons_obs.settings(cfg)
    if "volume" in req:
        s["volume"] = req["volume"]
    if "both" in req:
        s["pc_aussi"] = req["both"]
    if "tracks" in req:
        s["pistes"] = req["tracks"]
        if not isinstance(req["tracks"], list) or not req["tracks"]:
            raise ValueError("choisis au moins une piste")
    if req.get("mode") in ("pc", "obs"):
        s["sortie"] = req["mode"]
    s = sons_obs.settings({"soundboard": s})  # valeurs vérifiées
    if req.get("mode") == "obs":
        if current_app(cfg) != "obs":
            raise ValueError("choisir une piste n'est possible qu'avec OBS Studio")
        OBS_SOUNDS.install(s["pistes"])
    elif req.get("mode") == "pc":
        if req.get("remove"):
            OBS_SOUNDS.uninstall()
    elif "tracks" in req and s["sortie"] == "obs":
        OBS_SOUNDS.set_tracks(s["pistes"])
    edit_config(lambda data: data.__setitem__("soundboard", s))


def lan_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))  # aucun paquet n'est envoyé
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


class Handler(BaseHTTPRequestHandler):
    server_version = "StreamDeckMobile/1.0"

    def log_message(self, fmt, *args):
        line = str(args[0]) if args else ""
        if "/api/state" not in line and "/api/volume" not in line:
            sys.stderr.write("[%s] %s\n" % (time.strftime("%H:%M:%S"), fmt % args))

    def _send(self, body):
        """Envoi par morceaux : en un seul gros bloc, la page restait parfois bloquée ~20 s (constaté sous Windows)."""
        for i in range(0, len(body), 16384):
            self.wfile.write(body[i:i + 16384])

    def _json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self._send(body)

    def _authorized(self, cfg):
        token = self.headers.get("X-Token") or parse_qs(urlparse(self.path).query).get("t", [""])[0]
        return secrets.compare_digest(str(token), str(cfg["token"]))

    def _is_local(self):
        return self.client_address[0] in ("127.0.0.1", "::1", "::ffff:127.0.0.1")

    def _static(self, rel):
        full = os.path.normpath(os.path.join(WEB_DIR, rel))
        if not full.startswith(os.path.normpath(WEB_DIR) + os.sep) or not os.path.isfile(full):
            return self._json({"error": "introuvable"}, 404)
        with open(full, "rb") as f:
            body = f.read()
        self.send_response(200)
        self.send_header("Content-Type", MIME.get(os.path.splitext(full)[1], "application/octet-stream"))
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self._send(body)

    def do_GET(self):
        cfg = CONFIG.get()
        path = urlparse(self.path).path
        if path == "/":
            return self._static("index.html")
        if path.startswith("/son/"):  # OBS vient chercher le son à jouer : lien aléatoire de quelques secondes, sans code d'accès
            name = OBS_SOUNDS.file_for(path[5:].rsplit(".", 1)[0])
            try:
                with open(SOUNDS.path(name), "rb") as f:
                    body = f.read()
            except (ValueError, OSError):
                return self._json({"error": "introuvable"}, 404)
            self.send_response(200)
            self.send_header("Content-Type", "audio/wav" if name.lower().endswith(".wav") else "audio/mpeg")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            return self._send(body)
        if path == "/alertes" or path.startswith("/alertes/"):  # page d'alertes pour OBS : clé des alertes, pas le code d'accès
            return self._alerts_page(path)
        if path in ("/chat-ecran", "/chat-ecran/cfg", "/chat-ecran/yt"):  # chat à l'écran pour OBS : même clé que les alertes
            q = parse_qs(urlparse(self.path).query)
            if not ALERTS.check(q.get("k", [""])[0]):
                return self._json({"error": "adresse périmée : recopie-la depuis ⚙️ › Chat à l'écran"}, 403)
            if path == "/chat-ecran":
                return self._static("chat-ecran.html")
            if path == "/chat-ecran/cfg":
                return self._json({"cfg": chat_ecran.clean(cfg.get("chat_ecran")), "channel": live_channel(cfg) or "",
                                   "youtube": bool(cfg.get("youtube"))})
            try:
                since = int(q.get("since", ["0"])[0])
            except ValueError:
                since = 0
            return self._json(YOUTUBE.messages(since))
        if path in ("/objectif", "/objectif/poll"):  # objectif à l'écran pour OBS : même clé que les alertes
            if not ALERTS.check(parse_qs(urlparse(self.path).query).get("k", [""])[0]):
                return self._json({"error": "adresse périmée : recopie-la depuis ⚙️ › Objectifs à l'écran"}, 403)
            if path == "/objectif":
                return self._static("objectif.html")
            v = GOALS.view(parse_qs(urlparse(self.path).query).get("id", [""])[0])
            return self._json(v or {"error": "objectif supprimé"}, 200 if v else 404)
        if path == "/pair":
            if not self._is_local():
                return self._json({"error": "page disponible uniquement sur le PC"}, 403)
            return self._static("pair.html")
        if path == "/api/pairinfo":
            if not self._is_local():
                return self._json({"error": "interdit"}, 403)
            return self._json({"url": f"http://{lan_ip()}:{cfg.get('port', 8765)}/?t={cfg['token']}",
                               "app": "OBS" if current_app(cfg) == "obs" else "Streamlabs",
                               "detected": describe(cfg)})
        if path.startswith("/api/"):
            if not self._authorized(cfg):
                return self._json({"error": "code d'accès invalide"}, 401)
            if path == "/api/licence":
                return self._json(LICENCE.status())
            if not LICENCE.ok():  # bloqué : seulement de quoi entrer un code ou mettre à jour
                if path in ("/api/config", "/api/state"):
                    return self._json({"locked": True, "licence": LICENCE.status(), "version": VERSION, "number": NUMBER,
                                       "update": ONLINE.view(), "ui": load_ui(), "pages": [], "title": cfg.get("title", "Stream Deck")})
                return self._json({"ok": False, "locked": True, "error": LOCKED}, 403)
            if path == "/api/config":
                return self._json(public_config(cfg))
            if path == "/api/edit-info":
                info = edit_info(cfg, self._is_same_pc())
                info["detected"] = describe(cfg)
                info["hue"] = HUE.inventory()
                info["lsc"] = LSC.inventory()
                info["sounds"] = SOUNDS.list()
                info["items"] = items_by_scene(cfg)
                info["soundsInc"] = SOUNDS.included()
                info["alertFiles"] = ALERTS.list()
                info["goals"] = [{"id": g["id"], "title": g["title"]} for g in GOALS.list()]
                info["hotkeys"] = obs_hotkeys(cfg)
                info["plugins"] = plugins_info(cfg) if current_app(cfg) == "obs" else {}
                return self._json(info)
            if path == "/api/state":
                return self._json(get_state(cfg))
            if path == "/api/info":  # QR code et infos de connexion (bouton 📱 de l'interface)
                port = cfg.get("port", 8765)
                return self._json({"url": f"http://{lan_ip()}:{port}/?t={cfg['token']}",
                                   "address": f"http://{lan_ip()}:{port}", "token": cfg["token"],
                                   "app": "OBS" if current_app(cfg) == "obs" else "Streamlabs",
                                   "connection": connection_view(cfg, self._is_same_pc()),
                                   "detected": describe(cfg)})
            if path == "/api/connection":
                return self._json(connection_view(cfg, self._is_same_pc()))
            if path == "/api/twitch":  # état du compte Twitch (jamais le jeton)
                return self._json(TWITCH.status())
            if path == "/api/sound":  # écouter un son dans le navigateur (éditeur)
                try:
                    with open(SOUNDS.path(parse_qs(urlparse(self.path).query).get("name", [""])[0]), "rb") as f:
                        body = f.read()
                except (ValueError, OSError):
                    return self._json({"error": "son introuvable"}, 404)
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                return self._send(body)
            if path == "/api/youtube":  # chat YouTube : état et nouveaux messages depuis `since`
                q = parse_qs(urlparse(self.path).query)
                if "since" not in q:  # ⚙️ : état et valeur enregistrée
                    return self._json({**YOUTUBE.status(), "value": str(cfg.get("youtube") or "")})
                try:
                    since = int(q["since"][0])
                except ValueError:
                    since = 0
                return self._json(YOUTUBE.messages(since))
            if path == "/api/events":  # réactions au live : connexion au chat et derniers événements
                return self._json({**EVENTS.status(), "eventsub": ESUB.status() if ESUB else None})
            if path == "/api/goals":  # objectifs à l'écran
                return self._json(self._goals_info(cfg))
            if path == "/api/commands":  # commandes du chat
                return self._json({"list": COMMANDS.list(), "ready": chat_ready(), **COMMANDS.status()})
            if path == "/api/resume":  # résumés de fin de live
                return self._json(RESUME.view())
            if path == "/api/chatscreen":  # chat à l'écran
                return self._json(self._chatscreen_info(cfg))
            if path == "/api/alerts":  # alertes à l'écran : adresse, fichiers, page ouverte dans OBS ?
                return self._json(self._alerts_info(cfg))
            if path == "/api/automsg":  # messages automatiques : période, prochain envoi
                return self._json({"ok": True, "items": AUTO.status(), "ready": chat_ready(), "now": time.time()})
            if path == "/api/sounds":
                return self._json({"sounds": SOUNDS.list(), "included": SOUNDS.included(), "output": sound_output(cfg)})
            if path == "/api/backup":
                if not self._is_local():
                    return self._json({"local": False, "files": []})
                return self._json({"local": True, "files": sauvegarde.listing(DATA_DIR)})
            if path == "/api/hue":  # lampes, pièces et scènes Hue (jamais la clé du pont)
                return self._json(HUE.inventory())
            if path == "/api/lsc":  # lampes LSC / Smart Life (jamais les clés)
                return self._json({**LSC.inventory(), "local": self._is_local()})
            return self._json({"error": "introuvable"}, 404)
        return self._static(path.lstrip("/"))

    def _is_same_pc(self):
        """Le navigateur tourne sur le PC du serveur (localhost ou sa propre IP réseau)."""
        return self._is_local() or self.client_address[0].replace("::ffff:", "") == lan_ip()

    def _body(self, limit):
        length = int(self.headers.get("Content-Length", 0))
        if length > limit:
            raise ValueError("requête trop grosse")
        req = json.loads(self.rfile.read(length) or b"{}")
        if not isinstance(req, dict):
            raise ValueError("requête invalide")
        return req

    def _twitch(self, op):
        """Compte Twitch : connexion par code, déconnexion, Client ID, actions sur le chat."""
        try:
            req = self._body(5000)
            if op == "login":
                return self._json({"ok": True, **TWITCH.start_login()})
            if op == "cancel":
                TWITCH.cancel_login()
                return self._json({"ok": True, **TWITCH.status()})
            if op == "logout":
                TWITCH.logout()
                self.log_message("compte Twitch déconnecté")
                return self._json({"ok": True, **TWITCH.status()})
            if op == "clientid":
                cid = str(req.get("client_id") or "").strip()
                if cid and not re.match(r"^[A-Za-z0-9]{10,64}$", cid):
                    raise ValueError("Client ID invalide (lettres et chiffres uniquement)")
                edit_config(lambda data: data.__setitem__("twitch_client_id", cid) if cid else data.pop("twitch_client_id", None))
                CONFIG.get()
                return self._json({"ok": True, **TWITCH.status()})
            if op == "do":
                res = TWITCH.do(req)
                if req.get("action") not in ("say", "emotes"):
                    self.log_message("Twitch : %s", req.get("action"))
                return self._json(res)
        except (twitch.TwitchError, ValueError, TypeError) as e:
            return self._json({"ok": False, "error": str(e)}, 400)
        except OSError as e:
            return self._json({"ok": False, "error": f"impossible d'écrire : {e}"}, 500)
        return self._json({"error": "introuvable"}, 404)

    def _raw(self, limit):
        length = int(self.headers.get("Content-Length", 0))
        if not 0 < length <= limit:
            raise ValueError("fichier vide ou trop gros")
        return self.rfile.read(length)

    def _alerts_page(self, path):
        q = parse_qs(urlparse(self.path).query)
        if not ALERTS.check(q.get("k", [""])[0]):
            return self._json({"error": "adresse d'alertes périmée : recopie-la depuis ⚙️ › Alertes à l'écran"}, 403)
        if path == "/alertes":
            return self._static("alertes.html")
        if path == "/alertes/poll":
            try:
                since = int(q.get("since", ["-1"])[0])
            except ValueError:
                since = -1
            return self._json(ALERTS.since(since, q.get("p", [""])[0] != "1"))
        kind, _, name = path[len("/alertes/"):].partition("/")
        name = unquote(name)
        try:
            if kind == "f":
                p, mime = ALERTS.path(name), alertes.MIME[os.path.splitext(name)[1].lower()]
            elif kind == "son":
                p, mime = SOUNDS.path(name), "audio/wav" if name.lower().endswith(".wav") else "audio/mpeg"
            else:
                raise ValueError("introuvable")
            with open(p, "rb") as f:
                body = f.read()
        except (ValueError, OSError, KeyError):
            return self._json({"error": "introuvable"}, 404)
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Cache-Control", "max-age=3600")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        return self._send(body)

    def _chatscreen_info(self, cfg):
        base = lambda b: f"{b}/chat-ecran?k={ALERTS.key()}"  # noqa: E731
        return {"cfg": chat_ecran.clean(cfg.get("chat_ecran")), "url": base(obs_view_url()),
                "local": base(f"http://localhost:{cfg.get('port', 8765)}"), "obs": current_app(cfg) == "obs",
                "channel": live_channel(cfg) or "", "youtube": bool(cfg.get("youtube"))}

    def _live_extras(self, cfg, path):
        """Commandes du chat, résumé de fin de live, chat à l'écran."""
        try:
            req = self._body(40000)
            if path == "/api/commands":
                lst = commandes.clean_all(req.get("list"))
                edit_config(lambda d: d.__setitem__("commandes", lst))
                return self._json({"ok": True, "list": lst, "ready": chat_ready()})
            if path == "/api/resume":
                old = resume.clean(cfg.get("resume"))
                new = {"on": bool(req.get("on", old["on"])),
                       "discord": old["discord"] if req.get("discord") is None else str(req.get("discord")).strip()}
                new = resume.clean(new)
                edit_config(lambda d: d.__setitem__("resume", new))
                return self._json({"ok": True})
            if path == "/api/resume/test":
                lst = RESUME.data["list"]
                s = lst[-1] if lst else {**resume.new(time.time() - 7200), "peak": 42, "subs": 3, "gifts": 5, "bits": 500, "follows": 12,
                                         "raids": 1, "raiders": 25, "raiders_list": ["Exemple"], "chatters": 30}
                if not RESUME.send(s, test=True):
                    raise ValueError("colle d'abord l'adresse du webhook Discord")
                return self._json({"ok": True, "info": "Résumé envoyé sur Discord"})
            if req.get("op") == "obs":
                if current_app(cfg) != "obs":
                    raise ValueError("avec Streamlabs, ajoute une source « Navigateur » avec l'adresse copiée")
                scene, existed = objectifs.obs_add(lambda t, d=None: OBS.request(t, d), "", f"{obs_view_url()}/chat-ecran?k={ALERTS.key()}",
                                                   chat_ecran.SOURCE, 500, 700)
                return self._json({"ok": True, "info": "Chat à l'écran mis à jour dans OBS" if existed else
                                   f"Chat ajouté dans la scène « {scene} » : place-le où tu veux", **self._chatscreen_info(cfg)})
            c = chat_ecran.clean(req.get("cfg"))
            edit_config(lambda d: d.__setitem__("chat_ecran", c))
            return self._json({"ok": True})
        except (ValueError, StreamError, OSError) as e:
            return self._json({"ok": False, "error": str(e)}, 400)

    def _goals_info(self, cfg):
        base = lambda b: f"{b}/objectif?k={ALERTS.key()}&id="  # noqa: E731
        return {"goals": GOALS.list(), "url": base(obs_view_url()), "local": base(f"http://localhost:{cfg.get('port', 8765)}"),
                "obs": current_app(cfg) == "obs", "kinds": objectifs.KINDS}

    def _goals(self, cfg):
        """Objectifs : ajouter, modifier, supprimer, remettre à zéro, ajouter dans OBS."""
        try:
            req = self._body(4000)
            info = ""
            if req.get("op") == "obs":
                g = GOALS.get(req.get("id"))
                if not g:
                    raise ValueError("objectif introuvable")
                if current_app(cfg) != "obs":
                    raise ValueError("avec Streamlabs, ajoute une source « Navigateur » avec l'adresse de l'objectif")
                scene, existed = objectifs.obs_add(lambda t, d=None: OBS.request(t, d), g["title"],
                                                   f"{obs_view_url()}/objectif?k={ALERTS.key()}&id={g['id']}")
                info = "Objectif mis à jour dans OBS" if existed else f"Objectif ajouté dans la scène « {scene} » : place-le où tu veux"
            else:
                GOALS.edit(req)
            return self._json({"ok": True, "info": info, **self._goals_info(cfg)})
        except (ValueError, StreamError) as e:
            return self._json({"ok": False, "error": str(e)}, 400)

    def _alerts_info(self, cfg):
        out = {"url": alerts_url(), "local": alerts_url(f"http://localhost:{cfg.get('port', 8765)}"),
               "files": ALERTS.files(), "connected": ALERTS.connected(), "obs": None, "error": None}
        if current_app(cfg) != "obs":
            out["error"] = "les alertes s'ajoutent à la main dans Streamlabs : source « Navigateur » avec l'adresse ci-dessous"
        else:
            try:
                out["obs"] = OBS_ALERTS.installed()
            except StreamError as e:
                out["error"] = str(e)
        return out

    def _alerts(self, op):
        """Alertes à l'écran : fichiers, source dans OBS, essai, nouvelle adresse."""
        cfg = CONFIG.get()
        try:
            if op == "upload":
                name = parse_qs(urlparse(self.path).query).get("name", [""])[0]
                name = ALERTS.add(name, self._raw(alertes.MAX_FILE))
                self.log_message("image d'alerte ajoutée : %s", name)
                return self._json({"ok": True, "name": name, **self._alerts_info(cfg)})
            req = self._body(2000)
            if op == "delete":
                ALERTS.delete(req.get("name"))
            elif op == "obs":
                if current_app(cfg) != "obs":
                    raise ValueError("ajout automatique seulement avec OBS")
                if req.get("do") == "remove":
                    OBS_ALERTS.uninstall()
                else:
                    OBS_ALERTS.install(alerts_url())
            elif op == "replay":
                if not LICENCE.ok():
                    raise ValueError(LOCKED)
                ALERTS.replay()
            elif op == "test":
                if not LICENCE.ok():
                    raise ValueError(LOCKED)
                gifs = [n for n in ALERTS.list() if not n.lower().endswith((".mp4", ".webm"))]
                ALERTS.push({"type": "alert", "gif": gifs[0] if gifs else "", "fx": "confettis", "text": "{pseudo} vient de s'abonner !", "who": "Testeur",
                             "n": 1, "months": 1, "sound": "Fanfare.wav" if os.path.isfile(os.path.join(sons.BASE, "Fanfare.wav")) else ""})
            elif op == "newkey":
                ALERTS.new_key()
                if current_app(cfg) == "obs":
                    try:
                        OBS_ALERTS.update_url(alerts_url())
                    except StreamError:
                        pass
            else:
                return self._json({"error": "introuvable"}, 404)
            return self._json({"ok": True, **self._alerts_info(cfg)})
        except (ValueError, StreamError) as e:
            return self._json({"ok": False, "error": str(e)}, 400)
        except OSError as e:
            return self._json({"ok": False, "error": f"fichier inaccessible : {e}"}, 500)

    def _sound(self, op):
        """Sons du soundboard : ajouter, supprimer, choisir où ils sortent. Pour en jouer un : un bouton."""
        try:
            if op == "upload":
                name = parse_qs(urlparse(self.path).query).get("name", [""])[0]
                name = SOUNDS.add(name, self._raw(sons.MAX_FILE))
                self.log_message("son ajouté : %s", name)
                return self._json({"ok": True, "name": name, "sounds": SOUNDS.list()})
            if op == "output":
                save_sound_output(self._body(1000))
                return self._json({"ok": True, "output": sound_output(CONFIG.get())})
            if op == "delete":
                SOUNDS.delete(self._body(1000).get("name"))
                return self._json({"ok": True, "sounds": SOUNDS.list()})
        except (ValueError, StreamError) as e:
            return self._json({"ok": False, "error": str(e)}, 400)
        except OSError as e:
            return self._json({"ok": False, "error": f"fichier inaccessible : {e}"}, 500)
        return self._json({"error": "introuvable"}, 404)

    def _backup(self, op):
        """Sauvegarde / restauration des réglages. Une sauvegarde peut contenir des programmes à lancer et des mots de
        passe : uniquement depuis le navigateur de ce PC."""
        global TWITCH, HUE, LSC
        if not self._is_local():
            return self._json({"ok": False, "error": "uniquement depuis le navigateur du PC"}, 403)
        try:
            if op == "create":
                path = sauvegarde.create(DATA_DIR, bool(self._body(1000).get("secrets")))
                self.log_message("réglages sauvegardés : %s", os.path.basename(path))
                if IS_WIN:
                    subprocess.Popen(f'explorer /select,"{path}"')
                return self._json({"ok": True, "name": os.path.basename(path), "files": sauvegarde.listing(DATA_DIR)})
            if op in ("check", "open"):
                if op == "open":  # une sauvegarde de la liste
                    name = str(self._body(1000).get("name") or "")
                    if not sauvegarde.FILE_RE.match(name):
                        raise ValueError("sauvegarde introuvable")
                    with open(os.path.join(sauvegarde.folder(DATA_DIR), name), "rb") as f:
                        data = f.read()
                else:
                    data = self._raw(sauvegarde.MAX_ZIP)
                content, info = sauvegarde.read(data)
                info["id"] = secrets.token_hex(8)
                RESTORE.clear()
                RESTORE[info["id"]] = content
                return self._json({"ok": True, **info})
            if op == "apply":
                content = RESTORE.pop(str(self._body(1000).get("id")), None)
                if not content:
                    raise ValueError("choisis d'abord la sauvegarde")
                if SOUNDS.playing:  # un son en cours verrouille son fichier
                    SOUNDS.do({"do": "stop"})
                with WRITE_LOCK:
                    sauvegarde.restore(DATA_DIR, content, _atomic_write)
                if "twitch.json" in content[0]:
                    TWITCH = new_twitch()
                if "hue.json" in content[0]:
                    HUE = hue.Hue(HUE_PATH, lan_ip)
                if "tuya.json" in content[0]:
                    LSC = tuya.Lamps(TUYA_PATH)
                self.log_message("réglages restaurés")
                return self._json({"ok": True, "config": public_config(CONFIG.get())})
        except (ValueError, TypeError, KeyError) as e:
            return self._json({"ok": False, "error": str(e)}, 400)
        except OSError as e:
            return self._json({"ok": False, "error": f"fichier inaccessible : {e}"}, 500)
        return self._json({"error": "introuvable"}, 404)

    def _update(self, op):
        """Mise à jour depuis un zip. Ça remplace le programme : uniquement depuis le navigateur de ce PC."""
        if not self._is_local():
            return self._json({"ok": False, "error": "la mise à jour se fait uniquement depuis le navigateur du PC"}, 403)
        try:
            if op == "check":
                length = int(self.headers.get("Content-Length", 0))
                if not 0 < length <= maj.MAX_ZIP:
                    raise maj.UpdateError("fichier vide ou trop gros")
                res = UPDATER.check(self.rfile.read(length), VERSION)
                self.log_message("mise à jour vérifiée : %s", res["version"])
                return self._json({"ok": True, **res})
            if op == "online":  # « Rechercher maintenant »
                self._body(1000)
                ONLINE.check()
                return self._json({"ok": True, "update": ONLINE.view()})
            if op == "download":
                self._body(1000)
                ver, data = ONLINE.download()
                res = UPDATER.check(data, VERSION)
                if res["version"] != ver:
                    raise maj.UpdateError("le fichier publié ne correspond pas à la version annoncée")
                self.log_message("mise à jour téléchargée : %s", ver)
                return self._json({"ok": True, **res})
            if op == "auto":
                on = bool(self._body(1000).get("on"))
                edit_config(lambda data: data.__setitem__("maj_auto", on))
                CONFIG.get()
                return self._json({"ok": True, "update": ONLINE.view()})
            if op == "apply":
                ver = str(self._body(1000).get("version") or "")
                if SOUNDS.playing:  # un son inclus en cours verrouille son fichier
                    SOUNDS.do({"do": "stop"})
                with WRITE_LOCK:  # pas de réglage en cours d'écriture pendant la sauvegarde
                    UPDATER.apply(ver)
                self.log_message("mise à jour installée : %s, redémarrage", ver)
                self._json({"ok": True})
                threading.Timer(0.5, RESTART).start()
                return
        except (maj.UpdateError, ValueError) as e:
            self.log_message("mise à jour refusée : %s", e)
            return self._json({"ok": False, "error": str(e)}, 400)
        except OSError as e:
            return self._json({"ok": False, "error": f"mise à jour impossible : {e}"}, 500)
        return self._json({"error": "introuvable"}, 404)

    def _hue(self, op):
        """Pont Philips Hue : recherche, association, oubli. Les lampes ne se commandent QUE par les boutons."""
        try:
            req = self._body(2000)
            if op == "search":
                return self._json({"ok": True, "bridges": [{"host": b["host"], "name": b["name"]} for b in hue.search(lan_ip())]})
            if op == "pair":  # un essai : le navigateur recommence tant que le bouton du pont n'est pas pressé
                if not HUE.pair(req.get("host")):
                    return self._json({"ok": True, "waiting": True})
                self.log_message("pont Hue associé")
                return self._json({"ok": True, "hue": HUE.inventory()})
            if op == "forget":
                HUE.forget()
                self.log_message("pont Hue oublié")
                return self._json({"ok": True, "hue": HUE.inventory()})
        except (hue.HueError, ValueError, TypeError) as e:
            return self._json({"ok": False, "error": str(e)}, 400)
        except OSError as e:
            return self._json({"ok": False, "error": f"impossible d'écrire : {e}"}, 500)
        return self._json({"error": "introuvable"}, 404)

    def _lsc(self, op):
        """Lampes LSC / Smart Life : récupération des clés, oubli. Codes Tuya : seulement depuis le PC du serveur."""
        if not self._is_local():
            return self._json({"ok": False, "error": "uniquement depuis le navigateur du PC du Stream Deck"}, 403)
        try:
            req = self._body(2000)
            if op == "pair":
                n = LSC.pair(str(req.get("id") or "").strip()[:100], str(req.get("secret") or "").strip()[:100], req.get("keep") is not False)
                self.log_message("%d lampe(s) LSC / Smart Life ajoutée(s)", n)
                return self._json({"ok": True, "added": n, "lsc": {**LSC.inventory(), "local": True}})
            if op == "check":
                return self._json({"ok": True, "found": LSC.check()})
            if op == "forgetaccount":  # oublier l'Access ID / Secret mémorisés
                LSC.forget_account()
                return self._json({"ok": True, "lsc": {**LSC.inventory(), "local": True}})
            if op == "forget":
                LSC.forget()
                return self._json({"ok": True, "lsc": {**LSC.inventory(), "local": True}})
        except (hue.HueError, ValueError, TypeError) as e:
            return self._json({"ok": False, "error": str(e)}, 400)
        except OSError as e:
            return self._json({"ok": False, "error": f"impossible d'écrire : {e}"}, 500)
        return self._json({"error": "introuvable"}, 404)

    def _try(self, cfg):
        """« ▶ Essayer » de l'éditeur : l'action passe par les mêmes contrôles qu'un bouton enregistré (programmes et
        commandes : seulement depuis le PC du serveur), donc rien de plus que ce que l'éditeur permet déjà."""
        try:
            req = self._body(100000)
            old = None
            if req.get("event") is not None:
                old = (cfg.get("evenements") or [])[int(req["event"])].get("action")
            elif req.get("index") is not None:
                old = cfg["pages"][int(req["page"])]["buttons"][int(req["index"])].get("action")
        except (ValueError, KeyError, IndexError, TypeError, AttributeError):
            old = None
        try:
            ev = req.get("event") is not None or req.get("isEvent")
            chat = str(req.get("chat") or "").strip()[:500] if ev else ""
            if chat:  # réaction Twitch : le message du chat d'abord, comme pour de vrai
                if chat.startswith(("/", ".")):
                    raise ValueError("le message ne peut pas commencer par / ou .")
                chat_say(evenements.words(chat, "Testeur", 100, 3, "Ceci est un message de test"))
            a = req.get("action")
            if not (chat and isinstance(a, dict) and a.get("type") == "none"):
                action = clean_action(a, self._is_same_pc(), old)
                run_action(evenements.fill(action, "Testeur", 100, 3, "Ceci est un message de test") if ev else action, cfg)
            return self._json({"ok": True})
        except Exception as e:
            return self._json({"ok": False, "error": str(e)}, 400)

    def _event_test(self, cfg):
        """Bouton « Essayer » : lance une réaction enregistrée dans config.json."""
        try:
            i = self._body(500).get("index")
            lst = cfg.get("evenements")
            if not isinstance(i, int) or not isinstance(lst, list) or not 0 <= i < len(lst) or not isinstance(lst[i], dict):
                raise ValueError("réaction introuvable, recharge la page")
            r = lst[i]
            if r.get("chat") and r.get("event") in evenements.TW_ALL:
                chat_say(evenements.words(r["chat"], "Testeur", 100, 3, "Ceci est un message de test"))
            if isinstance(r.get("action"), dict):
                run_action(evenements.fill(r["action"], "Testeur", 100, 3, "Ceci est un message de test"), cfg)
            elif not r.get("chat"):
                raise ValueError("cette réaction n'a rien à faire")
            return self._json({"ok": True})
        except Exception as e:
            return self._json({"ok": False, "error": str(e)}, 400)

    def do_POST(self):
        cfg = CONFIG.get()
        path = urlparse(self.path).path
        if path not in ("/api/press", "/api/volume", "/api/color", "/api/edit", "/api/ui", "/api/connection", "/api/setup",
                        "/api/shortcut", "/api/events/test", "/api/try", "/api/automsg/test", "/api/licence", "/api/youtube", "/api/goals", "/api/commands",
                        "/api/resume", "/api/resume/test", "/api/chatscreen") and not path.startswith(("/api/twitch/", "/api/hue/", "/api/lsc/", "/api/update/", "/api/sound/", "/api/backup/", "/api/alerts/")):
            return self._json({"error": "introuvable"}, 404)
        if not self._authorized(cfg):
            return self._json({"error": "code d'accès invalide"}, 401)
        if path == "/api/licence":  # entrer ou changer le code d'activation
            try:
                st = LICENCE.set(str(self._body(2000).get("code") or ""))
            except licence.CodeError as e:
                return self._json({"ok": False, "error": str(e)}, 400)
            except (ValueError, TypeError, OSError) as e:
                return self._json({"ok": False, "error": f"code non enregistré : {e}"}, 400)
            self.log_message("code d'activation enregistré")
            return self._json({"ok": True, "licence": st})
        if not LICENCE.ok() and not path.startswith("/api/update/"):
            return self._json({"ok": False, "locked": True, "error": LOCKED}, 403)
        if path == "/api/events/test":
            return self._event_test(cfg)
        if path == "/api/try":
            return self._try(cfg)
        if path == "/api/automsg/test":  # « Envoyer maintenant » d'un message automatique enregistré
            try:
                i = self._body(500).get("index")
                lst = AUTO.rules()
                if not isinstance(i, int) or not 0 <= i < len(lst):
                    raise ValueError("message automatique introuvable, recharge la page")
                AUTO.send_now(lst[i])
                return self._json({"ok": True})
            except Exception as e:
                return self._json({"ok": False, "error": str(e)}, 400)
        if path == "/api/youtube":  # chaîne YouTube suivie (chat + réactions)
            try:
                value = youtube.clean_target(_text(self._body(1000).get("channel"), 300))
                edit_config(lambda c: c.update(youtube=value) if value else c.pop("youtube", None))
            except (ValueError, TypeError) as e:
                return self._json({"ok": False, "error": str(e)}, 400)
            except OSError as e:
                return self._json({"ok": False, "error": f"impossible d'écrire : {e}"}, 500)
            CONFIG.get()
            return self._json({"ok": True, "channel": value})
        if path == "/api/shortcut":  # raccourci Bureau + menu Démarrer : seulement depuis le PC du serveur
            if not IS_WIN or not self._is_local():
                return self._json({"ok": False, "error": "uniquement depuis le navigateur du PC (Windows)"}, 403)
            try:
                import raccourci
                raccourci.create_shortcuts(APP_DIR)
            except OSError as e:
                return self._json({"ok": False, "error": f"impossible de créer le raccourci : {e}"}, 500)
            self.log_message("raccourcis créés")
            return self._json({"ok": True})
        if path.startswith("/api/twitch/"):
            return self._twitch(path[len("/api/twitch/"):])
        if path.startswith("/api/sound/"):
            return self._sound(path[len("/api/sound/"):])
        if path.startswith("/api/alerts/"):
            return self._alerts(path[len("/api/alerts/"):])
        if path in ("/api/commands", "/api/resume", "/api/resume/test", "/api/chatscreen"):
            return self._live_extras(cfg, path)
        if path == "/api/goals":
            return self._goals(cfg)
        if path.startswith("/api/backup/"):
            return self._backup(path[len("/api/backup/"):])
        if path.startswith("/api/update/"):
            return self._update(path[len("/api/update/"):])
        if path.startswith("/api/hue/"):
            return self._hue(path[len("/api/hue/"):])
        if path.startswith("/api/lsc/"):
            return self._lsc(path[len("/api/lsc/"):])
        if path == "/api/connection":
            local = self._is_same_pc()
            try:
                req = self._body(5000)
                edit_config(lambda data: apply_connection(data, req, local))
            except (ValueError, TypeError) as e:
                return self._json({"ok": False, "error": str(e)}, 400)
            except OSError as e:
                return self._json({"ok": False, "error": f"impossible d'écrire config.json : {e}"}, 500)
            self.log_message("paramètres de connexion modifiés")
            cfg = CONFIG.get()  # recharge : le client OBS/Streamlabs se reconnecte avec les nouveaux paramètres
            return self._json({"ok": True, "connection": connection_view(cfg, local), "detected": describe(cfg)})
        if path == "/api/setup":  # assistant du premier lancement
            try:
                req = self._body(20000)
                edit_config(lambda data: apply_setup(data, req))
            except (ValueError, TypeError, KeyError, AttributeError) as e:
                return self._json({"ok": False, "error": str(e)}, 400)
            except OSError as e:
                return self._json({"ok": False, "error": f"impossible d'écrire config.json : {e}"}, 500)
            self.log_message("assistant de configuration : %s", "ignoré" if req.get("skip") else "boutons adaptés")
            return self._json({"ok": True, "config": public_config(CONFIG.get())})
        if path == "/api/ui":
            try:
                save_ui(self._body(100000).get("ui"))
                return self._json({"ok": True})
            except (ValueError, OSError) as e:
                return self._json({"ok": False, "error": f"sauvegarde impossible : {e}"}, 400)
        if path == "/api/edit":
            local = self._is_same_pc()
            try:
                req = self._body(100000)
                edit_config(lambda data: apply_edit(data, req, local))
            except (ValueError, TypeError, KeyError) as e:
                return self._json({"ok": False, "error": str(e)}, 400)
            except OSError as e:
                return self._json({"ok": False, "error": f"impossible d'écrire config.json : {e}"}, 500)
            self.log_message("édition : %s", req.get("op"))
            cfg = CONFIG.get()
            return self._json({"ok": True, "config": public_config(cfg), "edit": edit_info(cfg, local)})
        try:
            req = self._body(10000)
            button = cfg["pages"][int(req["page"])]["buttons"][int(req["button"])]
        except (ValueError, KeyError, IndexError, TypeError):
            return self._json({"ok": False, "error": "bouton introuvable"}, 400)
        try:
            if button.get("type") == "slider" and button.get("hue"):
                target = hue.clean_target(button["hue"])
                if path == "/api/color":  # roue des couleurs du curseur : uniquement la lampe de ce curseur (ou une de ses parties)
                    do = next((k for k in ("white", "bri", "toggle") if req.get(k)), "color")
                    if req.get("part"):
                        if not target.startswith("lsc:") or "-" in target:
                            raise ValueError("cette lampe n'a pas de partie séparée")
                        target = hue.clean_target(f"{target}-{req['part']}")
                    lamp_do({"do": do, "target": target, do: req.get(do)})
                    return self._json({"ok": True})
                if path == "/api/volume":
                    SEQ.cancel(lamps_of(target).seq_members(target))
                    lamps_of(target).slide(target, req["value"])
                    return self._json({"ok": True})
                lamp_do({"do": "toggle", "target": target})  # appui sur l'icône = allumer / éteindre
            elif path == "/api/color":
                raise ValueError("ce bouton n'est pas un curseur de lampe")
            elif button.get("type") == "slider":
                if path == "/api/volume":
                    set_volume(cfg, button["source"], req["value"])
                    return self._json({"ok": True})
                # appui sur l'icône du curseur = couper / rétablir la piste
                stream_action({"do": "toggle_mute", "source": button["source"]}, cfg)
            else:
                run_action(button.get("action", {}), cfg)
            self.log_message("bouton « %s » OK", button.get("label", "?"))
            return self._json({"ok": True})
        except Exception as e:  # on renvoie l'erreur au téléphone
            self.log_message("bouton « %s » ERREUR : %s", button.get("label", "?"), e)
            return self._json({"ok": False, "error": str(e)}, 500)


# --------------------------------------------------------------------------- #
#  Démarrage : icône en bas à droite (Windows, sans console) ou console classique
# --------------------------------------------------------------------------- #
LOG_PATH = os.path.join(DATA_DIR, "journal.log")
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "StreamDeckMobile"


def local_url(cfg, anchor=""):
    """Adresse de l'interface sur ce PC (#qr, #settings, #setup ouvrent directement la bonne fenêtre)."""
    return f"http://localhost:{cfg.get('port', 8765)}/?t={cfg['token']}{anchor}"


def setup_log():
    """Sans console (pythonw), tout ce qui est affiché part dans data/journal.log."""
    os.makedirs(DATA_DIR, exist_ok=True)
    try:
        if os.path.getsize(LOG_PATH) > 1_000_000:
            os.replace(LOG_PATH, os.path.join(DATA_DIR, "journal.ancien.log"))
    except OSError:
        pass
    f = open(LOG_PATH, "a", encoding="utf-8", buffering=1)
    sys.stdout = sys.stderr = f


def _autostart_cmd():
    import raccourci
    return f'"{raccourci.pythonw()}" "{os.path.abspath(__file__)}" --no-browser'


def autostart_enabled():
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            return bool(winreg.QueryValueEx(k, RUN_NAME)[0])
    except OSError:
        return False


def set_autostart(on):
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if on:
            winreg.SetValueEx(k, RUN_NAME, 0, winreg.REG_SZ, _autostart_cmd())
        else:
            try:
                winreg.DeleteValue(k, RUN_NAME)
            except OSError:
                pass


def already_running(port):
    """Vrai si c'est déjà notre Stream Deck qui occupe le port."""
    try:
        import urllib.request
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/manifest.json", timeout=2) as r:
            return b"Stream Deck" in r.read()
    except Exception:
        return False


def print_banner(cfg, console):
    port = cfg.get("port", 8765)
    print("  Stream Deck mobile — serveur démarré", time.strftime("le %d/%m/%Y à %H:%M"))
    if console:  # le code d'accès n'est pas écrit dans le journal
        print(f"  Sur ton téléphone (même Wi-Fi) : http://{lan_ip()}:{port}/?t={cfg['token']}")
        print(f"  Code d'accès : {cfg['token']}")
    print(f"  Sur ce PC : http://localhost:{port}  (QR code : bouton 📱 en haut de la page)")
    app = "OBS" if current_app(cfg) == "obs" else "Streamlabs"
    info = describe(cfg)
    if "error" in info:
        print(f"  {app} : {info['error']}")
    else:
        print(f"  {app} connecté. Scènes : {', '.join(info['scenes']) or '-'}")
        print(f"  Sources : {', '.join(info['audio']) or '-'}")
    lic = LICENCE.status()
    print("  Code d'activation :", "permanent" if lic["permanent"] else f"valable jusqu'au {lic['until']}" if lic["ok"]
          else f"ABSENT ou refusé ({lic['error'] or 'aucun code'}) : le Stream Deck est bloqué. Identifiant du PC : {lic['pc']}")
    if console:
        print("  Ctrl+C pour arrêter")
    print("=" * 60)
    return app, info


class Server(ThreadingHTTPServer):
    # Sous Windows, SO_REUSEADDR laisse deux programmes écouter le même port : on demande l'exclusivité,
    # pour qu'un 2e lancement voie que le Stream Deck tourne déjà.
    allow_reuse_address = not IS_WIN

    def server_bind(self):
        if IS_WIN and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def handle_error(self, request, client_address):
        # Téléphone en veille, onglet fermé, Wi-Fi qui décroche : la connexion se ferme pendant la réponse.
        # C'est normal et sans conséquence : on ne remplit pas le journal avec (erreurs 10053 / 10054).
        if isinstance(sys.exc_info()[1], (ConnectionError, TimeoutError)):
            return
        super().handle_error(request, client_address)


def new_twitch():
    return twitch.Twitch(TWITCH_PATH, lambda: CONFIG.get().get("twitch_client_id", ""))


def relaunch(httpd, use_tray):
    """Après une mise à jour : libère le port, relance le serveur avec les mêmes options puis s'arrête."""
    httpd.shutdown()
    httpd.server_close()
    args = [a for a in sys.argv[1:] if a not in ("--no-browser", "--apres-maj", "--tray")] + ["--no-browser", "--apres-maj"]
    if use_tray:
        args.append("--tray")
    flags = subprocess.CREATE_NEW_CONSOLE if IS_WIN and not use_tray else 0
    subprocess.Popen([sys.executable, os.path.abspath(__file__)] + args, creationflags=flags)


def open_server(port):
    """Ouvre le port. Juste après une mise à jour, laisse le temps à l'ancienne version de se fermer."""
    end = time.time() + (20 if "--apres-maj" in sys.argv else 0)
    while True:
        try:
            return Server(("0.0.0.0", port), Handler)
        except OSError:
            if time.time() >= end:
                raise
            time.sleep(0.3)


def main():
    global CONFIG, TWITCH, HUE, LSC, EVENTS, ESUB, AUTO, COMMANDS, RESUME, YOUTUBE, LICENCE, UPDATER, ONLINE, RESTART
    if "--verifier" in sys.argv:  # démarrage à blanc demandé par maj.py : les modules se chargent, c'est tout
        if IS_WIN:
            import raccourci  # noqa: F401
            import tray  # noqa: F401
        return
    use_tray = IS_WIN and "--console" not in sys.argv and (sys.stdout is None or "--tray" in sys.argv)
    if use_tray:
        setup_log()
    print("=" * 60)
    prepare_data()
    CONFIG = Config(CONFIG_PATH)
    LICENCE = licence.Licence(LICENCE_PATH)
    TWITCH = new_twitch()
    HUE = hue.Hue(HUE_PATH, lan_ip)
    LSC = tuya.Lamps(TUYA_PATH)
    YOUTUBE = youtube.YouTube(lambda: CONFIG.get().get("youtube"), lambda: evenements.wants_youtube(CONFIG.get()) or GOALS.need()[2] or RESUME.on(),
                              lambda ev: EVENTS.handle(ev))
    EVENTS = evenements.Events(CONFIG.get, lambda: live_channel(CONFIG.get()), lambda a: run_action(a, CONFIG.get()), lambda: SEQ.wait(90))
    COMMANDS = commandes.Commands(CONFIG.get, chat_say, lambda: (TWITCH.data or {}).get("login"), TWITCH.game, TWITCH.display)
    RESUME = resume.Summary(os.path.join(DATA_DIR, "resumes.json"), CONFIG.get, live_state, viewers_now)

    def on_event(ev):
        GOALS.count(ev)
        RESUME.count(ev)
    EVENTS.on_event = on_event
    EVENTS.on_chat = COMMANDS.line
    EVENTS.game = TWITCH.game
    EVENTS.shout = lambda login: TWITCH.do({"action": "shoutout", "channel": live_channel(CONFIG.get()), "user": login})
    EVENTS.extra = lambda: GOALS.need()[1] or COMMANDS.wanted() or RESUME.on()
    ESUB = eventsub.EventSub(TWITCH, lambda: (live_channel(CONFIG.get()), esub_wanted(CONFIG.get())), lambda ev: EVENTS.handle(ev))
    AUTO = messages_auto.AutoMessages(CONFIG.get, lambda: is_live(CONFIG.get()), chat_say, chat_ready)
    UPDATER = maj.Updater(DATA_DIR)
    ONLINE = maj.Online(VERSION, lambda: CONFIG.get().get("maj_auto", True) is not False)
    cfg = CONFIG.get()
    port = int(cfg.get("port", 8765))
    open_browser = "--no-browser" not in sys.argv
    try:
        httpd = open_server(port)
    except OSError as e:
        if already_running(port):  # déjà lancé (icône en bas à droite) : on ouvre juste l'interface
            print("  Le Stream Deck tourne déjà : ouverture de l'interface.")
            if open_browser:
                webbrowser.open(local_url(cfg))
            return
        msg = f"Impossible de démarrer : le port {port} est déjà utilisé par un autre programme ({e}).\n" \
              f"Change \"port\" dans {CONFIG_PATH} ou ferme l'autre programme."
        print("  " + msg)
        if use_tray:
            import tray
            tray.message_box(msg, error=True)
        sys.exit(1)

    YOUTUBE.start()
    ESUB.start()
    RESUME.start()
    EVENTS.start()  # après l'ouverture du port : un 2e lancement ne doit pas réagir aussi
    AUTO.start()
    if not use_tray:
        def restart():
            relaunch(httpd, False)
            os._exit(0)

        RESTART = restart
        ONLINE.watch(lambda v: print(f"  Nouvelle version disponible ({v}) : ⚙️ › Mise à jour du Stream Deck"))
        print_banner(cfg, console=True)
        if open_browser:
            # Ouvre directement l'interface (le code d'accès est passé dans l'adresse puis mémorisé par la page)
            threading.Timer(0.8, lambda: webbrowser.open(local_url(cfg))).start()
        try:
            httpd.serve_forever()
            time.sleep(30)  # arrêt demandé par une mise à jour : restart() termine le programme
        except KeyboardInterrupt:
            print("\nArrêt.")
        return

    import tray
    show = lambda anchor="": webbrowser.open(local_url(CONFIG.get(), anchor))

    def toggle_autostart():
        try:
            set_autostart(not autostart_enabled())
        except OSError as e:
            tray.message_box(f"Impossible de modifier le démarrage automatique : {e}", error=True)

    def make_shortcuts():
        try:
            import raccourci
            raccourci.create_shortcuts(APP_DIR)
            icon.notify("Raccourcis créés", "« Stream Deck mobile » est sur le Bureau et dans le menu Démarrer.")
        except OSError as e:
            tray.message_box(f"Impossible de créer les raccourcis : {e}", error=True)

    def menu():
        new = ONLINE.latest
        return ([{"label": "🔄 Nouvelle version : mettre à jour…", "action": lambda: show("#maj")}, None] if new else []) + [
            {"label": "Ouvrir le Stream Deck", "action": show, "default": True},
            {"label": "Connecter un téléphone (QR code)", "action": lambda: show("#qr")},
            {"label": "Paramètres", "action": lambda: show("#settings")},
            {"label": "Assistant de configuration", "action": lambda: show("#setup")},
            None,
            {"label": "Lancer au démarrage de Windows", "action": toggle_autostart, "checked": autostart_enabled()},
            {"label": "Créer le raccourci sur le Bureau", "action": make_shortcuts},
            {"label": "Ouvrir le journal", "action": lambda: os.startfile(LOG_PATH)},
            {"label": "Ouvrir le dossier des données", "action": lambda: os.startfile(DATA_DIR)},
            None,
            {"label": "Quitter", "action": lambda: icon.stop()},
        ]

    icon = tray.Tray(os.path.join(APP_DIR, "icone.ico"), "Stream Deck mobile — clic droit pour les options", menu, show)

    def restart():
        relaunch(httpd, True)
        icon.stop()  # retire l'icône puis termine le programme (fin de main)
        time.sleep(5)
        os._exit(0)

    RESTART = restart

    def after_start():
        icon.ready.wait(10)
        if open_browser:
            show()
        app, info = print_banner(CONFIG.get(), console=False)
        state = f"{app} connecté ✓" if "error" not in info else f"{app} : {info['error']}"
        title = "Stream Deck mobile est à jour ✓" if "--apres-maj" in sys.argv else "Stream Deck mobile est lancé"
        if not LICENCE.ok():
            title, state = "Stream Deck bloqué", "Il faut un code d'activation."
        icon.notify(title, f"{state}\nClic sur l'icône pour ouvrir, clic droit pour les options.")

    ONLINE.watch(lambda v: icon.notify("Nouvelle version du Stream Deck disponible",
                                       "Clic droit sur l'icône › Mettre à jour. Tes réglages sont conservés."))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    threading.Thread(target=after_start, daemon=True).start()
    icon.run()  # jusqu'à « Quitter »
    print("  Arrêt demandé depuis l'icône.")
    httpd.shutdown()
    os._exit(0)


if __name__ == "__main__":
    main()
