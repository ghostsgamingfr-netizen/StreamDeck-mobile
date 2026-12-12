"""
Soundboard joué PAR OBS (et pas par ce PC) : OBS a une source média à part, donc on choisit ses pistes audio
(ex. piste 6 seulement, pour que les sons ne soient pas dans la VOD). OBS peut être sur un autre PC : il télécharge le son
ici, avec un lien aléatoire valable quelques secondes (le code d'accès n'apparaît jamais dans OBS).

Pourquoi un lien éphémère : OBS relance tout seul une source réseau terminée, et au démarrage ; le lien ne répond alors plus.
"""
import secrets
import threading
import time

SOURCE = "Soundboard (Stream Deck)"
LINK_SECS = 15
DEFAULT = {"sortie": "pc", "pistes": [6], "volume": 100, "pc_aussi": False}


def settings(cfg):
    """Réglages du soundboard de config.json, valeurs fausses remplacées par celles par défaut."""
    s = cfg.get("soundboard")
    s = s if isinstance(s, dict) else {}
    tracks = s.get("pistes")
    tracks = sorted({t for t in tracks if type(t) is int and 1 <= t <= 6}) if isinstance(tracks, list) else []
    vol = s.get("volume")
    return {"sortie": "obs" if s.get("sortie") == "obs" else "pc", "pistes": tracks or [6],
            "volume": max(1, min(100, int(vol))) if type(vol) in (int, float) and vol == vol else 100,
            "pc_aussi": s.get("pc_aussi") is True}


class ObsSounds:
    def __init__(self, request, base_url):
        self.request = request        # OBS.request(type, data)
        self.base_url = base_url      # adresse de ce serveur vue par OBS
        self.lock = threading.RLock()
        self.links = {}               # clé aléatoire -> (nom du son, heure d'expiration)
        self.playing = {}             # nom -> numéro de lecture
        self.count = 0
        self.fetched = 0              # dernière lecture qu'OBS est vraiment venu chercher
        self.problem = ""

    # ---- Installation dans OBS ----
    def installed(self):
        return any(i.get("inputName") == SOURCE for i in self.request("GetInputList").get("inputs", []))

    def _items(self, scene):
        """Sources d'une scène, y compris dans ses groupes : (notre source, scènes imbriquées)."""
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

    def install(self, tracks=None):
        """Crée la source si besoin et la met une fois dans chaque scène. Les scènes incluses dans une autre sont
        sautées : sinon le son serait joué en double."""
        with self.lock:
            scenes = [s["sceneName"] for s in self.request("GetSceneList").get("scenes", [])]
            items = {s: self._items(s) for s in scenes}
            nested = set().union(*(x[1] for x in items.values())) if items else set()
            roots = [s for s in scenes if s not in nested]
            if not roots:
                raise ValueError("aucune scène trouvée dans OBS")
            self.problem = ""
            new = not self.installed()
            if new:
                self.request("CreateInput", {"sceneName": roots[0], "inputName": SOURCE, "inputKind": "ffmpeg_source",
                                             "inputSettings": self._input(""), "sceneItemEnabled": True})
                items[roots[0]][0].append(None)
            for s in scenes:
                mine = items[s][0]
                if s in roots and not mine:
                    self.request("CreateSceneItem", {"sceneName": s, "sourceName": SOURCE, "sceneItemEnabled": True})
                elif s not in roots:
                    for i in mine:
                        self.request("RemoveSceneItem", {"sceneName": s, "sceneItemId": i})
            if new or tracks:
                self.set_tracks(tracks or DEFAULT["pistes"])

    def set_tracks(self, tracks):
        self.request("SetInputAudioTracks", {"inputName": SOURCE, "inputAudioTracks": {str(n): n in tracks for n in range(1, 7)}})

    def uninstall(self):
        with self.lock:
            self.playing.clear()
            if self.installed():
                self.request("RemoveInput", {"inputName": SOURCE})

    def _param(self, cat, name, default=""):
        try:
            r = self.request("GetProfileParameter", {"parameterCategory": cat, "parameterName": name})
            v = r.get("parameterValue")
            return str(v if v not in (None, "") else r.get("defaultParameterValue") or default)
        except Exception:  # vieille version d'OBS ou réglage absent
            return default

    def profile(self):
        """Pistes du live et de la VOD Twitch d'après les réglages d'OBS (vod = None : pas de piste à part)."""
        mode = self._param("Output", "Mode")
        if not mode:
            return {"live": None, "vod": None}
        cat = "AdvOut" if mode.lower().startswith("adv") else "SimpleOutput"

        def num(name, default):
            v = self._param(cat, name, str(default)) if cat == "AdvOut" else str(default)
            return int(v) if v in ("1", "2", "3", "4", "5", "6") else default
        vod = self._param(cat, "VodTrackEnabled", "false").lower() in ("true", "1")
        return {"live": num("TrackIndex", 1), "vod": num("VodTrackIndex", 2) if vod else None}

    # ---- Lecture ----
    @staticmethod
    def _input(url):
        return {"is_local_file": False, "input": url, "restart_on_activate": False, "close_when_inactive": False,
                "clear_on_media_end": True, "reconnect_delay_sec": 60, "buffering_mb": 0, "seekable": False}

    def _set(self, url):
        self.request("SetInputSettings", {"inputName": SOURCE, "inputSettings": self._input(url), "overlay": True})

    def play(self, name, volume):
        with self.lock:
            if not self.installed():
                raise ValueError("la source Soundboard n'est plus dans OBS : ⚙️ › Personnalisation › Sons, bouton Installer")
            if not self._active():
                self.install()  # nouvelle scène créée depuis
                time.sleep(.1)
                if not self._active():
                    raise ValueError("la scène actuelle n'a pas la source Soundboard (elle est incluse dans une autre scène)")
            self.request("SetInputVolume", {"inputName": SOURCE, "inputVolumeMul": max(0.0, min(1.0, volume / 100))})
            now, key = time.time(), secrets.token_urlsafe(24)
            self.links = {k: v for k, v in self.links.items() if v[1] > now}
            self.count += 1
            me = self.count
            self.links[key] = (name, now + LINK_SECS, me)
            self._set(f"{self.base_url()}/son/{key}{name[-4:].lower()}")
            self.playing = {name: me}
        threading.Thread(target=self._watch, args=(me,), daemon=True).start()

    def _active(self):
        return bool(self.request("GetSourceActive", {"sourceName": SOURCE}).get("videoActive"))

    def file_for(self, key):
        """Nom du son demandé par OBS, ou None si le lien est faux ou expiré."""
        link = self.links.get(key)
        if not link or link[1] < time.time():
            return None
        self.fetched, self.problem = max(self.fetched, link[2]), ""
        return link[0]

    def stop(self):
        with self.lock:
            self.links.clear()
            if self.playing:
                self.playing.clear()
                self._set("")

    def _watch(self, me):
        """Attend la fin du son puis vide la source, pour qu'OBS n'essaie pas de la relancer."""
        start = time.time()
        while time.time() - start < 1800:
            time.sleep(.6)
            if me not in self.playing.values():
                return  # arrêté ou remplacé par un autre son
            age = time.time() - start
            if self.fetched < me and age < 6:
                continue
            try:
                state = self.request("GetMediaInputStatus", {"inputName": SOURCE}).get("mediaState", "")
            except Exception:
                break
            if self.fetched < me or (age > 1.5 and state not in ("OBS_MEDIA_STATE_PLAYING", "OBS_MEDIA_STATE_OPENING",
                                                                "OBS_MEDIA_STATE_BUFFERING", "OBS_MEDIA_STATE_PAUSED")):
                break
        with self.lock:
            if me not in self.playing.values():
                return
            self.playing.clear()
            if self.fetched < me:
                self.problem = "OBS n'arrive pas à joindre ce PC : autorise Python dans le pare-feu Windows (réseau privé)."
                print("[soundboard] " + self.problem)
            try:
                self._set("")
            except Exception:
                pass
