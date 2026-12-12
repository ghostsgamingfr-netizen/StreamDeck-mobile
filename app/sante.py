"""
Santé du live (OBS) : débit, images perdues, encodage, processeur, disque. OBS ne donne que des compteurs depuis le début :
on garde une minute de mesures pour dire ce qui se passe MAINTENANT.
"""
import collections
import threading
import time

KEEP = 60     # secondes de mesures gardées
WINDOW = 30   # pour les pourcentages
EVERY = 1.9   # s entre deux mesures, même si plusieurs appareils interrogent le serveur


def _num(d, key):
    v = d.get(key)
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and v == v else 0.0


class Health:
    def __init__(self):
        self.lock = threading.Lock()
        self.points = collections.deque()
        self.last = None

    def update(self, stream, recording, get_stats, now=None):
        """stream : réponse de GetStreamStatus ; get_stats : fonction qui appelle GetStats. None si rien n'est en cours."""
        now = time.monotonic() if now is None else now
        live = bool(stream.get("outputActive"))
        with self.lock:
            if not live and not recording:
                self.points.clear()
                self.last = None
                return None
            if self.last and self.points and 0 <= now - self.points[-1]["t"] < EVERY and self.points[-1]["live"] == live:
                return self.last
            st = get_stats()
            p = {"t": now, "live": live, "bytes": _num(stream, "outputBytes"), "drop": _num(stream, "outputSkippedFrames"),
                 "sent": _num(stream, "outputTotalFrames"), "enc": _num(st, "outputSkippedFrames"), "encT": _num(st, "outputTotalFrames"),
                 "ren": _num(st, "renderSkippedFrames"), "renT": _num(st, "renderTotalFrames")}
            old = self.points[-1] if self.points else None
            if old and (old["live"] != live or any(p[k] < old[k] for k in ("bytes", "sent", "encT", "renT"))):
                self.points.clear()  # nouveau live : les compteurs d'OBS sont repartis de zéro
            self.points.append(p)
            while now - self.points[0]["t"] > KEEP:
                self.points.popleft()
            self.last = self._view(p, stream, st, live, recording, now)
            return self.last

    def _since(self, secs, now):
        return next(x for x in self.points if now - x["t"] <= secs)

    def _view(self, p, stream, st, live, recording, now):
        a, b = self._since(WINDOW, now), self._since(10, now)

        def pct(lost, total):
            n = p[total] - a[total]
            return round(max(0.0, min(100.0, 100 * (p[lost] - a[lost]) / n)), 1) if n > 0 else None
        secs = p["t"] - b["t"]
        bitrate = round((p["bytes"] - b["bytes"]) * 8 / secs / 1000) if live and secs > 1 else None
        disk = _num(st, "availableDiskSpace")  # en Mo
        v = {"bitrate": bitrate, "drop": pct("drop", "sent") if live else None, "dropTotal": int(p["drop"]) if live else None,
             "encode": pct("enc", "encT"), "render": pct("ren", "renT"), "fps": round(_num(st, "activeFps"), 1),
             "cpu": round(_num(st, "cpuUsage"), 1), "disk": round(disk / 1024, 1) if disk else None,
             "congestion": round(100 * min(1.0, _num(stream, "outputCongestion"))) if live else None}
        issues = []  # (gravité, texte, conseil)

        def check(value, warn, bad, text, advice):
            if value is not None and value >= warn:
                issues.append((2 if value >= bad else 1, text, advice))
        if live and stream.get("outputReconnecting"):
            issues.append((3, "OBS se reconnecte à Twitch", "La connexion Internet du PC de stream a coupé."))
        elif live and secs >= 5 and bitrate == 0:
            issues.append((3, "Plus rien n'est envoyé à Twitch", "Vérifie la connexion Internet du PC de stream."))
        drop = f"{v['drop']:g} % des images perdues".replace(".", ",") if v["drop"] is not None else ""
        check(v["drop"], 1, 5, drop, "Connexion trop juste : baisse le débit vidéo dans OBS, ou passe en câble.")
        check(v["encode"], 1, 5, "L'encodage ne suit pas", "PC de stream trop chargé : préréglage d'encodeur plus rapide ou résolution plus basse.")
        check(v["render"], 1, 5, "OBS n'a pas le temps de dessiner l'image", "Carte graphique trop chargée : limite les images/s du jeu ou allège les scènes.")
        if not any(i[0] > 1 for i in issues):
            check(v["cpu"], 80, 101, "Processeur très chargé par OBS", "Ferme des programmes sur le PC de stream.")
            check(v["congestion"], 60, 101, "Connexion proche de la limite", "Évite les téléchargements pendant le live.")
        if recording and disk and disk < 5 * 1024:
            issues.append((2 if disk < 1024 else 1, f"Il reste {v['disk']:g} Go sur le disque d'enregistrement".replace(".", ","),
                           "Libère de la place : l'enregistrement s'arrêtera quand le disque sera plein."))
        issues.sort(key=lambda i: -i[0])
        top = issues[0][0] if issues else 0
        v.update(level="bad" if top >= 2 else "warn" if top else "ok",
                 issues=[{"text": t, "advice": c, "bad": g >= 2} for g, t, c in issues])
        return v
