"""
Réactions au live : un sub, des subs offerts, des bits ou un raid lancent une action (lampes, son, scène…).
Les événements sont lus dans le chat Twitch, en anonyme (IRC) : aucun compte ni autorisation nécessaire.
Les réactions sont dans config.json : "evenements": [{"event", "min", "label", "on", "action"}].
La connexion n'est ouverte que si au moins une réaction est activée.
"""
import os
import queue
import random
import re
import socket
import threading
import time

TWITCH = ("allsub", "sub", "gift", "bits", "raid")  # allsub = sub, réabonnement ou sub offert
YOUTUBE = ("yt_super", "yt_member", "yt_gift")      # Super Chat (montant), nouveau membre, abonnements offerts (youtube.py)
TYPES = TWITCH + YOUTUBE
COUNTED = ("gift", "bits", "raid", "yt_super", "yt_gift")  # ceux qui ont une quantité (réglage « à partir de »)
MAX_RULES = 30
CHANNEL_RE = re.compile(r"^[a-z0-9_]{2,25}$")
LINE_RE = re.compile(r"^(?:@(\S+) )?(?::(\S+) )?(\S+)(?: (.*))?$")


def parse_line(line):
    """Ligne IRC → (étiquettes, expéditeur, commande)."""
    m = LINE_RE.match(line)
    if not m:
        return {}, "", ""
    tags = dict(t.partition("=")[::2] for t in (m.group(1) or "").split(";") if t)
    return tags, (m.group(2) or "").split("!")[0], m.group(3)


def _int(v):
    try:
        return max(0, int(v))
    except (TypeError, ValueError):
        return 0


class Reader:
    """Traduit les messages du chat en événements, sans compter deux fois les subs offerts en lot."""

    def __init__(self):
        self.lots = []

    def event(self, line):
        tags, sender, cmd = parse_line(line)
        if tags.get("source-room-id") and tags["source-room-id"] != tags.get("room-id"):
            return None  # chat partagé : ça s'est passé sur une autre chaîne
        who = (tags.get("display-name") or tags.get("login") or sender or "?").replace("\\s", " ").strip()[:40]
        if cmd == "PRIVMSG":
            n = _int(tags.get("bits"))
            return {"event": "bits", "n": n, "who": who} if n else None
        if cmd != "USERNOTICE":
            return None
        kind = tags.get("msg-id")
        lot = tags.get("msg-param-community-gift-id") or tags.get("msg-param-origin-id")
        if kind in ("sub", "resub", "giftpaidupgrade", "anongiftpaidupgrade", "primepaidupgrade"):
            return {"event": "sub", "n": 1, "who": who}
        if kind in ("submysterygift", "anonsubmysterygift"):  # annonce du lot ; un message « subgift » par personne suit
            if lot:
                self.lots = (self.lots + [lot])[-50:]
            return {"event": "gift", "n": _int(tags.get("msg-param-mass-gift-count")) or 1, "who": who}
        if kind in ("subgift", "anonsubgift"):
            return None if lot and lot in self.lots else {"event": "gift", "n": 1, "who": who}
        if kind == "raid":
            return {"event": "raid", "n": _int(tags.get("msg-param-viewerCount")), "who": who}
        return None


def rules(cfg):
    lst = cfg.get("evenements")
    return [r for r in lst if isinstance(r, dict)] if isinstance(lst, list) else []


def active(cfg):
    return [r for r in rules(cfg) if r.get("on", True) and r.get("event") in TYPES and isinstance(r.get("action"), dict)]


def wants_youtube(cfg):
    return any(r["event"] in YOUTUBE for r in active(cfg))


def matching(cfg, ev):
    """Réactions à lancer. Avec plusieurs paliers (100 bits, 1000 bits…), seulement le plus haut atteint."""
    out = []
    for kind in TYPES:
        if kind == ev["event"] or kind == "allsub" and ev["event"] in ("sub", "gift"):
            ok = [(_int(r.get("min")) if kind in COUNTED else 0, r) for r in active(cfg) if r["event"] == kind]
            ok = [(m, r) for m, r in ok if m <= ev["n"]]
            out += [r for m, r in ok if m == max(x for x, _ in ok)]
    return out


def text(ev):
    n = ev["n"]
    return {"sub": f"{ev['who']} s'est abonné(e)",
            "gift": f"{ev['who']} a offert {n} sub{'s' if n > 1 else ''}",
            "bits": f"{ev['who']} : {n} bit{'s' if n > 1 else ''}",
            "raid": f"Raid de {ev['who']} ({n})",
            "yt_super": f"Super Chat de {ev['who']} ({ev.get('amount') or n})",
            "yt_member": f"{ev['who']} est devenu(e) membre (YouTube)",
            "yt_gift": f"{ev['who']} a offert {n} abonnement{'s' if n > 1 else ''} (YouTube)"}[ev["event"]]


class Events:
    def __init__(self, config, channel, run, settle):
        """config() → réglages ; channel() → chaîne à suivre ; run(action) ; settle() = attend la fin des lampes."""
        self.config, self.channel_fn, self.run, self.settle = config, channel, run, settle
        self.todo = queue.Queue(maxsize=20)
        self.connected, self.channel, self.error = False, "", None
        self.last = []  # derniers événements, pour ⚙️
        self.host = os.environ.get("STREAMDECK_TWITCH_IRC")  # tests : "127.0.0.1:PORT", sans chiffrement

    def start(self):
        for fn in (self._listen, self._work):
            threading.Thread(target=fn, daemon=True).start()

    def status(self):
        return {"connected": self.connected, "channel": self.channel or self._wanted(force=True), "error": self.error,
                "last": self.last[-5:][::-1]}

    # ---- Lecture du chat ----
    def _wanted(self, force=False):
        """Chaîne à suivre, "" si aucune réaction n'est activée."""
        if not force and not any(r["event"] in TWITCH for r in active(self.config())):
            return ""
        ch = str(self.channel_fn() or "").strip().lstrip("#@").lower()
        return ch if CHANNEL_RE.match(ch) else ""

    def _listen(self):
        wait = 3
        while True:
            try:
                ch = self._wanted()
                if not ch:
                    self.channel, self.error = "", None
                    time.sleep(2)
                    continue
                self.channel = ch
                if self._session(ch):
                    wait = 3
            except Exception as e:  # ce fil ne doit jamais s'arrêter
                self.error = "chat Twitch injoignable" if isinstance(e, OSError) else f"erreur : {e}"
            self.connected = False
            if self.error:
                time.sleep(wait)
                wait = min(60, wait * 2)

    def _open(self):
        host, port = (self.host or "irc.chat.twitch.tv:6697").split(":")
        sock = socket.create_connection((host, int(port)), timeout=10)
        if self.host:
            return sock
        import ssl
        return ssl.create_default_context().wrap_socket(sock, server_hostname=host)

    def _session(self, ch):
        """Une connexion. Rend la main si la chaîne ou les réactions changent ; OSError si la connexion est perdue."""
        sock, reader, buf = self._open(), Reader(), b""
        try:
            sock.sendall(f"CAP REQ :twitch.tv/tags twitch.tv/commands\r\nNICK justinfan{random.randint(10000, 99999)}\r\n"
                         f"JOIN #{ch}\r\n".encode())
            sock.settimeout(2)
            heard = checked = time.monotonic()
            pinged = False
            while True:
                now = time.monotonic()
                if now - checked > 2:
                    checked = now
                    if self._wanted() != ch:
                        return True
                if now - heard > 90:
                    raise OSError("plus de réponse")
                if now - heard > 60 and not pinged:
                    sock.sendall(b"PING :sd\r\n")
                    pinged = True
                try:
                    data = sock.recv(65536)
                except socket.timeout:
                    continue
                if not data:
                    raise OSError("connexion fermée")
                heard, pinged = time.monotonic(), False
                *lines, buf = (buf + data).split(b"\n")
                for raw in lines:
                    line = raw.decode("utf-8", "replace").strip("\r")
                    if line.startswith("PING"):
                        sock.sendall(("PONG" + line[4:] + "\r\n").encode())
                    elif " ROOMSTATE #" in line:  # on est bien dans le salon
                        self.connected, self.error = True, None
                    elif " RECONNECT" in line[:40] and not line.startswith("@"):
                        return True
                    else:
                        ev = reader.event(line)
                        if ev:
                            self.handle(ev)
        finally:
            sock.close()

    # ---- Réactions ----
    def handle(self, ev):
        hit = matching(self.config(), ev)
        self.last = (self.last + [{"text": text(ev), "t": int(time.time()), "n": len(hit)}])[-5:]
        for r in hit:
            self.launch(r)

    def launch(self, rule):
        try:
            self.todo.put_nowait(rule)
        except queue.Full:
            print("[réactions] trop d'événements d'un coup : réaction ignorée")
            return False
        return True

    def _work(self):
        """Une réaction à la fois : la suivante attend que les lampes aient fini."""
        while True:
            rule = self.todo.get()
            name = rule.get("label") or rule.get("event")
            try:
                self.run(rule["action"])
                print(f"[réactions] « {name} » OK")
            except Exception as e:
                self.last = (self.last + [{"text": f"« {name} » : {e}", "t": int(time.time()), "bad": True}])[-5:]
                print(f"[réactions] « {name} » ERREUR : {e}")
            self.settle()
