"""Commandes du chat Twitch (!discord, !reseaux…) : le Stream Deck répond tout seul avec le compte Twitch connecté.

config.json « commandes » : [{cmd, aliases[], reply, on, pause (s), level all|sub|vip|mod}]. Le chat est lu par evenements.py
(IRC anonyme côté serveur) ; chaque message qui commence par « ! » passe par Commands.line().
"""
import re
import threading
import time

NAME_RE = re.compile(r"^[a-z0-9_àâäéèêëîïôöùûüç-]{1,25}$")
LEVELS = ("all", "sub", "vip", "mod")
MAX = 50
PAUSE = 30
# Badges Twitch qui donnent chaque niveau (le niveau du dessus a aussi ceux du dessous)
RANKS = {"broadcaster": 3, "moderator": 2, "vip": 1, "subscriber": 0.5, "founder": 0.5}
NEED = {"all": 0, "sub": 0.5, "vip": 1, "mod": 2}


def _int(v, lo, hi, default):
    try:
        return max(lo, min(hi, int(v)))
    except (TypeError, ValueError):
        return default


def clean(c):
    if not isinstance(c, dict):
        raise ValueError("commande invalide")
    cmd = str(c.get("cmd") or "").strip().lstrip("!").lower()
    if not NAME_RE.match(cmd):
        raise ValueError("nom de commande invalide : un seul mot, sans espace (ex. discord)")
    raw = c.get("aliases") or []
    if isinstance(raw, str):
        raw = raw.replace(",", " ").split()
    aliases = []
    for a in raw[:5]:
        a = str(a).strip().lstrip("!").lower()
        if NAME_RE.match(a) and a != cmd and a not in aliases:
            aliases.append(a)
    reply = " ".join(str(c.get("reply") or "").split())[:450]
    if not reply:
        raise ValueError("écris la réponse du Stream Deck")
    if reply[0] in "/.!":
        raise ValueError("la réponse ne peut pas commencer par / . ou !")
    level = c.get("level") if c.get("level") in LEVELS else "all"
    return {"cmd": cmd, "aliases": aliases, "reply": reply, "on": c.get("on", True) is not False,
            "pause": _int(c.get("pause"), 0, 3600, PAUSE), "level": level}


def clean_all(lst):
    if not isinstance(lst, list):
        raise ValueError("liste de commandes invalide")
    out, seen = [], set()
    for c in lst[:MAX]:
        c = clean(c)
        for n in [c["cmd"]] + c["aliases"]:
            if n in seen:
                raise ValueError(f"!{n} est utilisée deux fois")
            seen.add(n)
        out.append(c)
    return out


def rank(badges):
    r = 0
    for b in str(badges or "").split(","):
        r = max(r, RANKS.get(b.split("/")[0], 0))
    return r


def parse(line):
    """(tags, login, texte) d'une ligne PRIVMSG de l'IRC Twitch, sinon None."""
    if " PRIVMSG #" not in line:
        return None
    tags = {}
    if line.startswith("@"):
        raw, _, line = line[1:].partition(" ")
        for kv in raw.split(";"):
            k, _, v = kv.partition("=")
            tags[k] = v
    prefix, _, rest = line.partition(" PRIVMSG #")
    text = rest.partition(" :")[2]
    login = prefix.lstrip(":").split("!")[0].lower()
    return tags, login, text


class Commands:
    def __init__(self, config, say, me=lambda: "", game=None, display=None):
        """config() → réglages ; say(message) écrit dans le chat ; me() = compte qui répond (jamais à lui-même)."""
        self.config, self.say, self.me, self.game, self.display = config, say, me, game, display
        self.cool, self.last, self.lock = {}, [], threading.Lock()

    def list(self):
        try:
            return clean_all(self.config().get("commandes") or [])
        except ValueError:
            return []

    def wanted(self):
        return any(c["on"] for c in self.list())

    def status(self):
        return {"last": self.last[-5:][::-1]}

    def line(self, line):
        p = parse(line)
        if not p or not p[2].startswith("!"):
            return None
        tags, login, text = p
        if login and login == str(self.me() or "").lower():
            return None
        word, _, rest = text[1:].strip().partition(" ")
        word = word.lower()
        for c in self.list():
            if not c["on"] or word not in [c["cmd"]] + c["aliases"]:
                continue
            if rank(tags.get("badges")) < NEED[c["level"]]:
                return None
            now = time.monotonic()
            with self.lock:
                if now - self.cool.get(c["cmd"], -1e9) < c["pause"]:
                    return None
                self.cool[c["cmd"]] = now
            who = (tags.get("display-name") or login).replace("\\s", " ").strip()[:40]
            target = rest.split()[0].lstrip("@") if rest.split() else who
            typed = bool(rest.split()) and "{cible}" in c["reply"] and self.display
            msg = c["reply"].replace("{pseudo}", who)
            if not typed:
                msg = msg.replace("{cible}", target[:40])
            msg = msg.lstrip("/.!")[:500]
            game = target if "{jeu}" in msg else ""
            threading.Thread(target=self._send, args=(c["cmd"], who, msg, game, target[:40] if typed else ""), daemon=True).start()
            return msg
        return None

    def _send(self, cmd, who, msg, game="", target=""):
        try:
            if target:  # {cible} = nom officiel Twitch (avec ses majuscules), sinon tel qu'il a été tapé
                msg = msg.replace("{cible}", str(self.display(target) or target)[:40]).lstrip("/.!")[:500]
            if game:  # {jeu} = catégorie Twitch de {cible} (ou de la personne)
                msg = msg.replace("{jeu}", (self.game(game.lower()) if self.game else "") or "?")
            self.say(msg)
            self.last = (self.last + [{"text": f"!{cmd} par {who}", "t": int(time.time())}])[-5:]
        except Exception as e:  # noqa: BLE001
            self.last = (self.last + [{"text": f"!{cmd} : {e}", "t": int(time.time()), "bad": True}])[-5:]
            print(f"[commandes] !{cmd} ERREUR : {e}")
