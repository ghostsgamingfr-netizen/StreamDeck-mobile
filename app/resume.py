"""Résumé de fin de live : durée, pic de spectateurs, subs, bits, follows, raids, Super Chat, personnes qui ont parlé.

data/resumes.json = {"current": live en cours | null, "list": [20 derniers résumés]}. Envoi sur Discord en option (webhook
de l'utilisateur, dans config.json « resume » {on, discord}) : l'adresse n'est jamais renvoyée au navigateur.
"""
import json
import os
import re
import threading
import time
import urllib.request

KEEP = 20
WEBHOOK_RE = re.compile(r"^https://(discord\.com|discordapp\.com|ptb\.discord\.com|canary\.discord\.com)/api/webhooks/\d+/[\w-]+$")
MIN_SECS = 120  # plus court = un essai, pas de résumé


def clean(r):
    r = r if isinstance(r, dict) else {}
    url = str(r.get("discord") or "").strip()
    if url and not WEBHOOK_RE.match(url):
        raise ValueError("adresse de webhook Discord invalide (https://discord.com/api/webhooks/…)")
    return {"on": bool(r.get("on")), "discord": url}


def _fmt_secs(s):
    h, m = divmod(int(s) // 60, 60)
    return f"{h} h {m:02d}" if h else f"{m} min"


def _n(v):
    return f"{int(v):,}".replace(",", " ")


def text(s):
    """Le résumé en quelques lignes (Discord et ⚙️)."""
    d = time.strftime("%d/%m/%Y", time.localtime(s["start"]))
    lines = [f"📊 **Résumé du live du {d}** · {_fmt_secs(s['end'] - s['start'])}"]
    if s.get("peak"):
        lines.append(f"👀 Pic : {_n(s['peak'])} spectateurs")
    bits = []
    if s["subs"] or s["gifts"]:
        bits.append(f"⭐ {_n(s['subs'])} sub{'s' if s['subs'] > 1 else ''}" + (f" + {_n(s['gifts'])} offerts" if s["gifts"] else ""))
    if s["bits"]:
        bits.append(f"💎 {_n(s['bits'])} bits")
    if s["follows"]:
        bits.append(f"💜 {_n(s['follows'])} follow{'s' if s['follows'] > 1 else ''}")
    if s["raids"]:
        bits.append(f"🚀 {s['raids']} raid{'s' if s['raids'] > 1 else ''} ({_n(s['raiders'])} personnes)")
    if s["points"]:
        bits.append(f"🎁 {_n(s['points'])} récompense{'s' if s['points'] > 1 else ''} de points")
    if s["super"]:
        bits.append(f"▶️ {s['supers']} Super Chat ({s['super']:.2f})".replace(".", ","))
    if s["members"]:
        bits.append(f"▶️ {_n(s['members'])} membres")
    if bits:
        lines.append(" · ".join(bits))
    if s["chatters"]:
        lines.append(f"💬 {_n(s['chatters'])} personnes ont parlé dans le chat" if s["chatters"] > 1 else "💬 1 personne a parlé dans le chat")
    if s.get("raiders_list"):
        lines.append("🙏 Merci aux raids de " + ", ".join(s["raiders_list"][:10]))
    return "\n".join(lines)


def new(now=None):
    return {"start": int(now or time.time()), "end": int(now or time.time()), "peak": 0, "subs": 0, "gifts": 0, "bits": 0,
            "follows": 0, "raids": 0, "raiders": 0, "raiders_list": [], "points": 0, "super": 0.0, "supers": 0, "members": 0,
            "chatters": 0}


class Summary:
    def __init__(self, path, config, live, viewers):
        """live() → True / False / None (OBS injoignable) ; viewers() → spectateurs Twitch ou None."""
        self.path, self.config, self.live_fn, self.viewers_fn = path, config, live, viewers
        self.lock = threading.Lock()
        self.data = self._load()
        self.people, self.off, self.dirty, self.error = set(), 0, False, None

    def _load(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                d = json.load(f)
            if isinstance(d, dict) and isinstance(d.get("list"), list):
                return {"current": d.get("current") if isinstance(d.get("current"), dict) else None, "list": d["list"][-KEEP:]}
        except (OSError, ValueError):
            pass
        return {"current": None, "list": []}

    def _save(self):
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.data, f, ensure_ascii=False)
        os.replace(tmp, self.path)
        self.dirty = False

    def on(self):
        return clean(self.config().get("resume")).get("on")

    def need_chat(self):
        return self.on()

    def start(self):
        threading.Thread(target=self._loop, daemon=True).start()

    def view(self):
        with self.lock:
            cur = self.data["current"]
            return {"on": self.on(), "current": {**cur, "text": text({**cur, "end": int(time.time())})} if cur else None,
                    "list": [{**s, "text": text(s)} for s in self.data["list"][::-1]], "error": self.error,
                    "discord": bool(clean(self.config().get("resume")).get("discord"))}

    def count(self, ev):
        with self.lock:
            s = self.data["current"]
            if not s:
                return
            e, n = ev.get("event"), ev.get("n") or 1
            if e == "sub":
                s["subs"] += 1
            elif e == "gift":
                s["gifts"] += int(n)
            elif e == "bits":
                s["bits"] += int(n)
            elif e == "follow":
                s["follows"] += 1
            elif e == "raid":
                s["raids"] += 1
                s["raiders"] += int(n)
                if ev.get("who") and ev["who"] not in s["raiders_list"]:
                    s["raiders_list"] = (s["raiders_list"] + [ev["who"]])[-20:]
            elif e == "points":
                s["points"] += 1
            elif e == "yt_super":
                s["supers"] += 1
                try:
                    s["super"] = round(s["super"] + float(n), 2)
                except (TypeError, ValueError):
                    pass
            elif e in ("yt_member", "yt_gift"):
                s["members"] += int(n)
            elif e in ("hello", "yt_hello"):
                uid = str(ev.get("id") or ev.get("who") or "").lower()
                if not uid or uid in self.people:
                    return
                self.people.add(uid)
                s["chatters"] = len(self.people)
            else:
                return
            self.dirty = True

    def _loop(self):
        while True:
            try:
                self._tick()
            except Exception as e:  # noqa: BLE001 — ce fil ne doit jamais s'arrêter
                self.error = str(e)[:200]
            time.sleep(20)

    def _tick(self):
        if not self.on():
            with self.lock:
                if self.data["current"]:
                    self.data["current"] = None
                    self._save()
            return
        live = self.live_fn()
        if live is None:  # OBS injoignable : on ne décide rien
            return
        finished = None
        with self.lock:
            cur = self.data["current"]
            if live:
                self.off = 0
                if not cur:
                    cur = self.data["current"] = new()
                    self.people = set()
                v = self.viewers_fn()
                if isinstance(v, int) and v > cur["peak"]:
                    cur["peak"] = v
                cur["end"] = int(time.time())
                self.dirty = True
            elif cur:
                self.off += 1
                if self.off >= 3:  # une minute hors ligne : le live est fini (une coupure de quelques secondes ne compte pas)
                    self.data["current"] = None
                    if cur["end"] - cur["start"] >= MIN_SECS:
                        self.data["list"] = (self.data["list"] + [cur])[-KEEP:]
                        finished = cur
                    self.dirty = True
            if self.dirty:
                self._save()
        if finished:
            self.send(finished)

    def send(self, s, test=False):
        """Envoie le résumé sur Discord (si une adresse est réglée). Renvoie True si envoyé."""
        url = clean(self.config().get("resume")).get("discord")
        if not url:
            return False
        body = json.dumps({"content": ("🧪 Test : " if test else "") + text(s), "allowed_mentions": {"parse": []}}).encode()
        req = urllib.request.Request(url, body, {"Content-Type": "application/json", "User-Agent": "StreamDeck-mobile"})
        try:
            urllib.request.urlopen(req, timeout=15).read()
            self.error = None
            return True
        except Exception as e:  # noqa: BLE001
            self.error = f"Discord : {e}"[:200]
            raise ValueError(self.error) from None
