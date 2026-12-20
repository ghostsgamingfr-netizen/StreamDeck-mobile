"""
Réactions au live : un sub, des subs offerts, des bits, un raid ou l'arrivée de quelqu'un dans le chat lancent une action.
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

TWITCH = ("allsub", "sub", "gift", "bits", "raid", "hello")  # allsub = sub, réabonnement ou sub offert (lus dans le chat)
EVENTSUB = ("follow", "points")  # follows et points de chaîne : compte Twitch connecté (eventsub.py)
TW_ALL = TWITCH + EVENTSUB  # réactions Twitch (message possible dans le chat)
YOUTUBE = ("yt_super", "yt_member", "yt_gift", "yt_hello")  # Super Chat (montant), nouveau membre, abonnements offerts (youtube.py)
TYPES = TWITCH + EVENTSUB + YOUTUBE
COUNTED = ("gift", "bits", "raid", "yt_super", "yt_gift")  # ceux qui ont une quantité (réglage « à partir de »)
HELLO = ("hello", "yt_hello")  # 1er message d'une personne pendant le live (ni Twitch ni YouTube ne signalent les simples spectateurs)
PAUSE = 60          # secondes entre deux lancements d'une même réaction d'arrivée (réglable : "pause")
FORGET_AFTER = 3 * 3600  # chat silencieux depuis 3 h : nouveau live, tout le monde redevient « nouveau »
BOTS = {"nightbot", "streamelements", "streamlabs", "moobot", "fossabot", "wizebot", "sery_bot", "soundalerts", "kofistreambot",
        "botrixoficial", "tangiabot", "blerp", "pokemoncommunitygame", "commanderroot", "streamstickers", "frostytoolsdotcom",
        "own3d", "creatisbot", "deepbot", "phantombot", "coebot", "lumiastream", "mixitupbot", "sery bot"}
MAX_RULES = 30
SUBS = ("new", "resub", "prime")  # sorte de sub, pour ne réagir qu'à certains (réglage « subs » ; vide = tous)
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

    def event(self, line, hello=False):
        """hello=True : l'arrivée de la personne dans le chat (pour un message normal), sinon sub, bits…"""
        tags, sender, cmd = parse_line(line)
        if tags.get("source-room-id") and tags["source-room-id"] != tags.get("room-id"):
            return None  # chat partagé : ça s'est passé sur une autre chaîne
        who = (tags.get("display-name") or tags.get("login") or sender or "?").replace("\\s", " ").strip()[:40]
        if cmd == "PRIVMSG":
            if hello:
                if "broadcaster/" in tags.get("badges", ""):
                    return None
                login = (tags.get("login") or sender or "").lower()
                return {"event": "hello", "n": 1, "who": who, "id": tags.get("user-id") or login, "login": login,
                        "first": tags.get("first-msg") == "1"}
            n = _int(tags.get("bits"))
            if not n:
                return None
            said = line.split(" PRIVMSG ", 1)[-1].partition(" :")[2]
            said = " ".join(w for w in said.split() if not re.match(r"^[A-Za-z]+\d+$", w))
            return {"event": "bits", "n": n, "who": who, "message": said[:500]}
        if cmd != "USERNOTICE" or hello:
            return None
        kind = tags.get("msg-id")
        lot = tags.get("msg-param-community-gift-id") or tags.get("msg-param-origin-id")
        if kind in ("sub", "resub", "giftpaidupgrade", "anongiftpaidupgrade", "primepaidupgrade"):
            sort = "resub" if kind == "resub" else "prime" if tags.get("msg-param-sub-plan") == "Prime" else "new"
            return {"event": "sub", "n": 1, "who": who, "sub": sort, "months": _int(tags.get("msg-param-cumulative-months")) or 1}
        if kind in ("submysterygift", "anonsubmysterygift"):  # annonce du lot ; un message « subgift » par personne suit
            if lot:
                self.lots = (self.lots + [lot])[-50:]
            return {"event": "gift", "n": _int(tags.get("msg-param-mass-gift-count")) or 1, "who": who}
        if kind in ("subgift", "anonsubgift"):
            return None if lot and lot in self.lots else {"event": "gift", "n": 1, "who": who}
        if kind == "raid":
            login = (tags.get("msg-param-login") or tags.get("login") or "").lower()
            return {"event": "raid", "n": _int(tags.get("msg-param-viewerCount")), "who": who, "login": login if CHANNEL_RE.match(login) else ""}
        return None


def rules(cfg):
    lst = cfg.get("evenements")
    return [r for r in lst if isinstance(r, dict)] if isinstance(lst, list) else []


def active(cfg):
    """Réactions activées : une action, et/ou un message dans le chat (Twitch seulement)."""
    return [r for r in rules(cfg) if r.get("on", True) and r.get("event") in TYPES
            and (isinstance(r.get("action"), dict) or r.get("chat") and r["event"] in TW_ALL or r.get("shoutout") and r["event"] == "raid")]


def wants_eventsub(cfg):
    return {r["event"] for r in active(cfg) if r["event"] in EVENTSUB}


def wants_youtube(cfg):
    return any(r["event"] in YOUTUBE for r in active(cfg))


def ignored(rule, key="ignore"):
    """Pseudos d'une réaction d'arrivée, en minuscules : "ignore" (à ignorer) ou "pseudos" (seulement eux)."""
    return {x.strip().lstrip("@").lower() for x in str(rule.get(key) or "").split(",") if x.strip()}


def _welcome(r, ev):
    if r.get("nouveaux") and ev["event"] == "hello" and not ev.get("first"):
        return False
    names = {str(ev.get("who") or "").strip().lstrip("@").lower(), str(ev.get("login") or "").lower()} - {""}
    only = ignored(r, "pseudos")
    if only:  # ex. faire clignoter les lampes quand son modo arrive
        return bool(names & only) and not names & ignored(r)
    return not names & (BOTS | ignored(r))


def matching(cfg, ev):
    """Réactions à lancer. Avec plusieurs paliers (100 bits, 1000 bits…), seulement le plus haut atteint."""
    out = []
    for kind in TYPES:
        if kind == ev["event"] or kind == "allsub" and ev["event"] in ("sub", "gift"):
            ok = [(_int(r.get("min")) if kind in COUNTED else 0, r) for r in active(cfg) if r["event"] == kind
                  and (kind not in HELLO or _welcome(r, ev))
                  and not (ev["event"] == "sub" and r.get("subs") and ev.get("sub", "new") not in r["subs"])
                  and not (kind == "points" and r.get("reward") and str(r["reward"]).strip().casefold()
                           != str(ev.get("reward") or "").strip().casefold())]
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
            "yt_gift": f"{ev['who']} a offert {n} abonnement{'s' if n > 1 else ''} (YouTube)",
            "hello": f"{ev['who']} arrive dans le chat" + (" (1er message sur la chaîne)" if ev.get("first") else ""),
            "follow": f"{ev['who']} suit la chaîne",
            "points": f"{ev['who']} : « {ev.get('reward') or '?'} » ({n} points)",
            "yt_hello": f"{ev['who']} arrive dans le chat YouTube"}[ev["event"]]


def rule_key(r):
    return repr((r.get("event"), r.get("label"), r.get("ignore"), r.get("pseudos"), r.get("action")))


def words(message, who, n=None, months=None, text=None):
    """{pseudo}, {n} (bits, subs offerts, personnes du raid…), {mois} (réabonnement) et {message} (texte de la personne :
    bits, points de chaîne, Super Chat) dans un message du chat."""
    name = str(who or "").strip().lstrip("/.!@ ")[:40] or "?"
    out = str(message).replace("{pseudo}", name).replace("{n}", str(n if n is not None else 1)).replace("{mois}", str(months or 1))
    out = out.replace("{message}", " ".join(str(text or "").split())[:300])
    return out.lstrip("/.")[:500]  # jamais une commande du chat (/ban…) fabriquée avec un pseudo


def game_in(v, game):
    """Remplace {jeu} partout (messages, voix, texte d'alerte)."""
    if isinstance(v, str):
        return v.replace("{jeu}", game)
    if isinstance(v, dict):
        return {k: game_in(x, game) for k, x in v.items()}
    if isinstance(v, list):
        return [game_in(x, game) for x in v]
    return v


def fill(action, who, n=None, months=None, text=None):
    """« {pseudo} », « {n} », « {mois} », « {message} » dans un message Twitch (say, announce) et la voix (tts)."""
    if isinstance(action, dict):
        if action.get("type") in ("twitch", "tts") and isinstance(action.get("message"), str):
            return {**action, "message": words(action["message"], who, n, months, text)}
        if action.get("type") == "alert":  # la page d'alertes remplace {pseudo} {n} {mois} {message} elle-même (pseudo en couleur)
            return {**action, "who": str(who or "").strip().lstrip("/.!@ ")[:40] or "?", "n": n if n is not None else 1,
                    "months": months or 1, "said": " ".join(str(text or "").split())[:300]}
        return {k: fill(v, who, n, months, text) if isinstance(v, (dict, list)) else v for k, v in action.items()}
    if isinstance(action, list):
        return [fill(x, who, n, months, text) for x in action]
    return action


class Events:
    def __init__(self, config, channel, run, settle):
        """config() → réglages ; channel() → chaîne à suivre ; run(action) ; settle() = attend la fin des lampes."""
        self.config, self.channel_fn, self.run, self.settle = config, channel, run, settle
        self.todo = queue.Queue(maxsize=20)
        self.connected, self.channel, self.error = False, "", None
        self.last = []  # derniers événements, pour ⚙️
        self.seen, self.seen_t, self.cool = {}, 0, {}  # arrivées : personnes déjà vues pendant ce live, pauses
        self.lock = threading.Lock()
        self.host = os.environ.get("STREAMDECK_TWITCH_IRC")  # tests : "127.0.0.1:PORT", sans chiffrement
        self.on_event = None  # appelé pour chaque événement (objectifs à l'écran)
        self.extra = lambda: False  # True = lire le chat même sans réaction (ex. un objectif de subs ou de bits)
        self.on_chat = None  # appelé pour chaque ligne du chat (commandes !discord…)
        self.shout = None  # shout(login) : shoutout Twitch (réaction à un raid)
        self.game = None  # game(login) → catégorie Twitch de la personne, pour {jeu}

    def start(self):
        for fn in (self._listen, self._work):
            threading.Thread(target=fn, daemon=True).start()

    def status(self):
        return {"connected": self.connected, "channel": self.channel or self._wanted(force=True), "error": self.error,
                "last": self.last[-5:][::-1]}

    # ---- Lecture du chat ----
    def _wanted(self, force=False):
        """Chaîne à suivre, "" si aucune réaction n'est activée."""
        if not force and not self.extra() and not any(r["event"] in TWITCH for r in active(self.config())):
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
                        if self.on_chat and " PRIVMSG #" in line:
                            try:
                                self.on_chat(line)
                            except Exception as e:  # noqa: BLE001
                                print(f"[commandes] erreur : {e}")
                        for ev in (reader.event(line), reader.event(line, True)):
                            if ev:
                                self.handle(ev)
        finally:
            sock.close()

    # ---- Réactions ----
    def new_live(self):
        """Début d'un live : tout le monde redevient « nouveau » dans le chat."""
        with self.lock:
            self.seen, self.cool = {}, {}

    def _arrived(self, ev):
        """True la 1re fois qu'on voit cette personne pendant ce live (old = message d'avant la connexion : juste noté)."""
        now = time.time()
        with self.lock:
            if now - self.seen_t > FORGET_AFTER:
                self.seen = {}
            self.seen_t = now
            people = self.seen.setdefault(ev["event"], set())
            uid = str(ev.get("id") or ev.get("who") or "").lower()
            if not uid or uid in people:
                return False
            if len(people) < 20000:
                people.add(uid)
            return not ev.get("old")

    def handle(self, ev):
        if ev["event"] == "follow" and not self._arrived(ev):
            return  # follow, unfollow, refollow : une seule fois par live
        if self.on_event:
            try:
                self.on_event(ev)  # objectifs à l'écran
            except Exception as e:  # noqa: BLE001
                print(f"[objectifs] erreur : {e}")
        if ev["event"] in HELLO:
            if not ev.get("id") and not ev.get("who") or not any(r["event"] == ev["event"] for r in active(self.config())):
                return
            if not self._arrived(ev):
                return
        hit = matching(self.config(), ev)
        if ev["event"] in HELLO:
            now, ready = time.monotonic(), []
            with self.lock:
                for r in hit:
                    k = rule_key(r)
                    if now - self.cool.get(k, -1e9) >= max(0, _int(r.get("pause", PAUSE))):
                        self.cool[k] = now
                        ready.append(r)
            if not hit:
                return  # bot, pseudo ignoré, pas un nouveau : rien à signaler
            pause = len(ready) < len(hit)
            hit = ready
            self.last = (self.last + [{"text": text(ev) + (" (pause entre deux arrivées)" if pause and not hit else ""),
                                       "t": int(time.time()), "n": len(hit)}])[-5:]
        else:
            self.last = (self.last + [{"text": text(ev), "t": int(time.time()), "n": len(hit)}])[-5:]
        for r in hit:
            self.launch(r, ev)

    def launch(self, rule, ev=None):
        if ev and ev.get("who"):
            n, months, said = ev.get("n"), ev.get("months"), ev.get("message")
            rule = {**rule, "action": fill(rule.get("action"), ev["who"], n, months, said)}
            if rule.get("chat"):
                rule["chat"] = words(rule["chat"], ev["who"], n, months, said)
            if rule.get("shoutout"):
                rule["_login"] = ev.get("login") or ""
            if "{jeu}" in repr((rule.get("chat"), rule.get("action"))):
                rule["_game"] = ev.get("login") or str(ev["who"]).strip().lower()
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
                if "_game" in rule:  # {jeu} : catégorie Twitch de la personne (cherchée ici, hors du fil du chat)
                    g = (self.game(rule["_game"]) if self.game and rule["_game"] else "") or "?"
                    rule = {**rule, "chat": game_in(rule.get("chat"), g), "action": game_in(rule.get("action"), g)}
                if rule.get("chat") and rule.get("event") in TW_ALL:  # remerciement dans le chat, avant les lampes / sons
                    self.run({"type": "twitch", "do": "say", "message": rule["chat"], "channel": self.channel or self.channel_fn()})
                if isinstance(rule.get("action"), dict):
                    self.run(rule["action"])
                if rule.get("shoutout") and rule.get("_login") and self.shout:  # après le merci : Twitch limite à 1 shoutout / 2 min
                    self.shout(rule["_login"])
                print(f"[réactions] « {name} » OK")
            except Exception as e:
                self.last = (self.last + [{"text": f"« {name} » : {e}", "t": int(time.time()), "bad": True}])[-5:]
                print(f"[réactions] « {name} » ERREUR : {e}")
            self.settle()
