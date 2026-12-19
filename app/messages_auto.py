"""Messages automatiques dans le chat Twitch : rappels, partenariat d'une soirée, réseaux sociaux…

config.json "messages_auto" : [{label, on, messages: [..], every (minutes, 0 = une seule fois), delay (minutes avant le 1er),
quand: "live" | "date" | "jours", start / end ("AAAA-MM-JJTHH:MM", quand = date), days ([0-6], 0 = lundi), from / to ("HH:MM",
quand = jours), live (seulement pendant le live, pour date / jours)}].
Envoyés avec le compte Twitch connecté (⚙️), dans la chaîne du live. Rien n'est envoyé sans compte connecté.
"""
import datetime
import re
import threading
import time

MAX_RULES = 30
MAX_MESSAGES = 10
WHEN = ("live", "date", "jours")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$")
HOUR_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
TICK = 10  # secondes entre deux vérifications


def _date(text):
    try:
        return datetime.datetime.strptime(text, "%Y-%m-%dT%H:%M") if text else None
    except ValueError:
        return None


def _num(v, lo, hi, what):
    try:
        n = int(float(v if v not in (None, "") else 0))
    except (TypeError, ValueError, OverflowError):
        n = lo - 1
    if not lo <= n <= hi:
        raise ValueError(f"{what} : entre {lo} et {hi}")
    return n


def clean(data, old=None):
    """Règle venue du navigateur → règle enregistrée (lève ValueError avec un message en français)."""
    if not isinstance(data, dict):
        raise ValueError("message automatique invalide")
    raw = data.get("messages")
    if isinstance(raw, str):
        raw = raw.split("\n")
    msgs = [str(m).strip()[:500] for m in (raw if isinstance(raw, list) else []) if str(m).strip()]
    if not msgs:
        raise ValueError("écris au moins un message")
    if len(msgs) > MAX_MESSAGES:
        raise ValueError(f"{MAX_MESSAGES} messages maximum (un par ligne)")
    if any(m.startswith(("/", ".")) for m in msgs):
        raise ValueError("un message ne peut pas commencer par / ou . (ce serait une commande du chat)")
    when = data.get("quand") if data.get("quand") in WHEN else "live"
    r = {"label": str(data.get("label") or "").strip()[:40], "on": (old or {}).get("on", True) is not False, "messages": msgs,
         "every": _num(data.get("every"), 0, 1440, "intervalle (minutes, 0 = une seule fois)"),
         "delay": _num(data.get("delay"), 0, 1440, "délai avant le premier message (minutes)"), "quand": when}
    if r["every"] and r["every"] < 2:
        raise ValueError("au moins 2 minutes entre deux messages (pour ne pas spammer le chat)")
    if when == "date":
        start, end = _date(data.get("start")), _date(data.get("end"))
        if not start:
            raise ValueError("choisis la date et l'heure de début")
        if data.get("end") and not end:
            raise ValueError("date de fin invalide")
        if end and end <= start:
            raise ValueError("la fin doit être après le début")
        r["start"] = start.strftime("%Y-%m-%dT%H:%M")
        if end:
            r["end"] = end.strftime("%Y-%m-%dT%H:%M")
    if when == "jours":
        days = sorted({int(d) for d in (data.get("days") or []) if str(d).isdigit() and 0 <= int(d) <= 6})
        if not days:
            raise ValueError("coche au moins un jour")
        for k in ("from", "to"):
            if not HOUR_RE.match(str(data.get(k) or "")):
                raise ValueError("heures de début et de fin au format HH:MM")
        r.update({"days": days, "from": data["from"], "to": data["to"]})
    if when != "live":
        r["live"] = bool(data.get("live"))
    return r


def view(r):
    return {"label": r.get("label") or "", "on": r.get("on", True) is not False, "messages": list(r.get("messages") or []),
            "every": r.get("every", 15), "delay": r.get("delay", 0), "quand": r.get("quand", "live"), "start": r.get("start", ""),
            "end": r.get("end", ""), "days": r.get("days", []), "from": r.get("from", "20:00"), "to": r.get("to", "23:00"),
            "live": bool(r.get("live"))}


def in_window(r, now, live):
    """La règle est-elle dans sa période d'envoi ? now = datetime local, live = en train de streamer."""
    when = r.get("quand", "live")
    if when == "live":
        return live
    if r.get("live") and not live:
        return False
    if when == "date":
        start, end = _date(r.get("start")), _date(r.get("end"))
        return bool(start) and start <= now and (end is None or now < end)
    if when == "jours":
        a, b = r.get("from", "00:00"), r.get("to", "00:00")
        t, day = now.strftime("%H:%M"), now.weekday()
        if a < b:  # même jour (ex. 20:00 → 23:00)
            return day in r.get("days", []) and a <= t < b
        # passe minuit (ex. 21:00 → 02:00) ou toute la journée (a == b) : la fin du créneau compte pour le jour de départ
        return day in r.get("days", []) and t >= a or (day - 1) % 7 in r.get("days", []) and t < b and a != b
    return False


def key(r):
    return repr((r.get("label"), r.get("messages"), r.get("quand"), r.get("start"), r.get("days"), r.get("from")))


class AutoMessages:
    """Un fil qui vérifie toutes les 10 s quelles règles sont dans leur période, et envoie le message suivant quand c'est l'heure."""

    def __init__(self, config, is_live, say, ready):
        """config() → config.json ; is_live() → bool ; say(message) envoie dans le chat ; ready() → None ou raison de ne pas envoyer."""
        self.config, self.is_live, self.say, self.ready = config, is_live, say, ready
        self.st = {}  # clé → {since, next, last, i, error}
        self.lock = threading.Lock()

    def rules(self):
        lst = self.config().get("messages_auto")
        return [r for r in lst if isinstance(r, dict)] if isinstance(lst, list) else []

    def start(self):
        threading.Thread(target=self._loop, daemon=True, name="messages-auto").start()

    def _loop(self):
        while True:
            try:
                self.tick()
            except Exception as e:  # ne jamais arrêter le fil
                print(f"[messages auto] {e}")
            time.sleep(TICK)

    def tick(self, now=None):
        rules = [r for r in self.rules() if r.get("on", True) is not False and r.get("messages")]
        if not rules:
            self.st.clear()
            return
        now = now or datetime.datetime.now()
        t, live = time.time(), self.is_live()
        with self.lock:
            keep = set()
            for r in rules:
                k = key(r)
                keep.add(k)
                s = self.st.setdefault(k, {"since": None, "next": None, "last": None, "i": 0, "error": None})
                if not in_window(r, now, live):
                    s["since"] = s["next"] = None  # prochaine période : on recommence (délai, message unique)
                    continue
                if s["since"] is None:
                    s["since"], s["next"] = t, t + 60 * int(r.get("delay") or 0)
                if s["next"] is not None and t >= s["next"]:
                    why = self.ready()
                    if why:
                        s["error"], s["next"] = why, t + 60  # réessaie dans une minute
                        continue
                    msg = r["messages"][s["i"] % len(r["messages"])]
                    try:
                        self.say(msg)
                        s.update(last=t, error=None, i=s["i"] + 1)
                        print(f"[messages auto] « {r.get('label') or msg[:30]} » envoyé")
                    except Exception as e:
                        s["error"] = str(e)
                    every = int(r.get("every") or 0)
                    s["next"] = t + 60 * every if every else None  # 0 = une seule fois par période
            for k in list(self.st):
                if k not in keep:
                    del self.st[k]

    def status(self):
        """Pour ⚙️ : dans la période ou non, prochain envoi, dernier envoi, erreur (même ordre que config.json)."""
        now, live = datetime.datetime.now(), self.is_live()
        out = []
        for r in self.rules():
            s = self.st.get(key(r)) or {}
            out.append({"active": r.get("on", True) is not False and in_window(r, now, live), "next": s.get("next"),
                        "started": s.get("since") is not None, "last": s.get("last"), "error": s.get("error")})
        return out

    def send_now(self, r):
        """« Envoyer maintenant » : le message suivant de la règle, tout de suite."""
        why = self.ready()
        if why:
            raise ValueError(why)
        with self.lock:
            s = self.st.setdefault(key(r), {"since": None, "next": None, "last": None, "i": 0, "error": None})
            self.say(r["messages"][s["i"] % len(r["messages"])])
            s.update(last=time.time(), error=None, i=s["i"] + 1)
