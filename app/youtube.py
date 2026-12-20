"""
Chat YouTube en lecture (sans compte) : messages, Super Chats, nouveaux membres et abonnements offerts.
Le PC lit le chat comme la page YouTube le fait (interface interne de YouTube, pas une API officielle :
si YouTube change son site, il faudra une mise à jour). config.json : "youtube" = @pseudo, lien de chaîne ou de live.
La lecture ne tourne que si quelqu'un regarde le chat ou si une réaction YouTube est activée.
"""
import gzip
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request

BASE = os.environ.get("STREAMDECK_YOUTUBE", "https://www.youtube.com").rstrip("/")  # tests : faux YouTube
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
HANDLE_RE = re.compile(r"^@[\w.\-·]{3,40}$", re.U)
CHANNEL_RE = re.compile(r"^UC[\w-]{22}$")
VIDEO_RE = re.compile(r"^[\w-]{11}$")
KEEP = 300          # messages gardés pour le navigateur
WATCH = 30          # secondes : le chat reste lu tant qu'un navigateur l'a demandé récemment
FIND_EVERY = 60     # secondes entre deux recherches du live


class YouTubeError(Exception):
    pass


def parse_target(value):
    """@pseudo, lien de chaîne, lien de live ou identifiant → ("handle"|"channel"|"video", valeur) ; None si vide."""
    v = str(value or "").strip()
    if not v:
        return None
    m = re.search(r"(?:youtu\.be/|[?&]v=|/live/|/shorts/)([\w-]{11})(?![\w-])", v)
    if m:
        return ("video", m.group(1))
    m = re.search(r"youtube\.com/(@[^/?#\s]+)", v) or re.match(r"^(@[^/?#\s]+)$", v)
    if m:
        h = urllib.request.unquote(m.group(1))
        if HANDLE_RE.match(h):
            return ("handle", h)
    m = re.search(r"(?:/channel/)?(UC[\w-]{22})(?![\w-])", v)
    if m:
        return ("channel", m.group(1))
    if VIDEO_RE.match(v) and not v.startswith("UC"):
        return ("video", v)
    if HANDLE_RE.match("@" + v):  # pseudo tapé sans @
        return ("handle", "@" + v)
    raise ValueError("chaîne YouTube non reconnue : mets ton @pseudo ou le lien de ta chaîne")


def clean_target(value):
    """Valeur enregistrée dans config.json."""
    t = parse_target(value)
    return "" if not t else ("https://youtu.be/" + t[1] if t[0] == "video" else t[1])


def _get(url, data=None):
    headers = {"User-Agent": UA, "Accept-Language": "fr-FR,fr;q=0.9", "Accept-Encoding": "gzip", "Cookie": "SOCS=CAI"}
    if data is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(data).encode()
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=data, headers=headers), timeout=15) as r:
            raw = r.read(8 * 1024 * 1024)
            if r.headers.get("Content-Encoding") == "gzip":
                raw = gzip.decompress(raw)
            return r.geturl(), raw.decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        raise YouTubeError("chaîne YouTube introuvable" if e.code == 404 else f"YouTube a répondu {e.code}")
    except (urllib.error.URLError, OSError) as e:
        raise YouTubeError("YouTube injoignable") from e


def _initial(html):
    m = re.search(r'(?:window\["ytInitialData"\]|var ytInitialData)\s*=\s*(\{.+?\});\s*</script>', html, re.S)
    if not m:
        return None
    try:
        return json.loads(m.group(1))
    except ValueError:
        return None


def _txt(x):
    """Texte YouTube ({simpleText} ou {runs}) → chaîne."""
    if not isinstance(x, dict):
        return ""
    if "simpleText" in x:
        return str(x["simpleText"])
    return "".join(str(r.get("text") or (r.get("emoji") or {}).get("emojiId") or "") for r in x.get("runs") or [] if isinstance(r, dict))


def _runs(x):
    """Message → morceaux [{t: texte} | {e: image, a: texte}] (émojis de la chaîne en image, les autres en texte)."""
    out = []
    for r in (x or {}).get("runs") or []:
        if not isinstance(r, dict):
            continue
        if "emoji" in r:
            e = r["emoji"] or {}
            alt = ((e.get("shortcuts") or [""])[0] or e.get("emojiId") or "")[:60]
            url = (((e.get("image") or {}).get("thumbnails") or [{}])[-1] or {}).get("url") or ""
            if e.get("isCustomEmoji") and url.startswith("https://"):
                out.append({"e": url[:500], "a": alt})
            else:
                out.append({"t": str(e.get("emojiId") or alt)[:20]})
        elif r.get("text"):
            out.append({"t": str(r["text"])[:500]})
    return out[:200]


def _amount(s):
    """« 5,00 € », « $1,000.00 » → 5.0, 1000.0"""
    m = re.search(r"\d[\d\s.,\u202f\xa0]*", s or "")
    if not m:
        return 0.0
    n = re.sub(r"[\s\u202f\xa0]", "", m.group(0)).rstrip(".,")
    if "," in n and "." in n:
        n = n.replace(",", "") if n.rfind(".") > n.rfind(",") else n.replace(".", "").replace(",", ".")
    elif "," in n:
        n = n.replace(",", ".") if len(n.split(",")[-1]) <= 2 else n.replace(",", "")
    elif n.count(".") == 1 and len(n.split(".")[-1]) == 3:
        n = n.replace(".", "")
    try:
        return float(n)
    except ValueError:
        return 0.0


def _badges(r):
    out = []
    for b in r.get("authorBadges") or []:
        b = (b or {}).get("liveChatAuthorBadgeRenderer") or {}
        icon = ((b.get("icon") or {}).get("iconType") or "").lower()
        if icon in ("owner", "moderator", "verified"):
            out.append(icon)
        elif "customThumbnail" in b:  # badge de membre (image choisie par la chaîne)
            out.append("member")
    return out


def _color(argb):
    try:
        return "#%06x" % (int(argb) & 0xFFFFFF)
    except (TypeError, ValueError):
        return ""


def parse_item(item):
    """Élément du chat → (message pour le navigateur, événement pour les réactions | None) ; None si ignoré."""
    if not isinstance(item, dict) or not item:
        return None
    kind, r = next(iter(item.items()))
    if not isinstance(r, dict):
        return None
    m = {"yid": str(r.get("id") or "")[:120], "who": _txt(r.get("authorName"))[:60] or "?",
         "uid": str(r.get("authorExternalChannelId") or "")[:40], "badges": _badges(r), "runs": _runs(r.get("message"))}
    try:
        m["ts"] = int(r.get("timestampUsec") or 0) // 1000
    except ValueError:
        m["ts"] = 0
    ev = None
    if kind == "liveChatTextMessageRenderer":
        m["kind"] = "msg"
        if "owner" not in m["badges"]:  # arrivée dans le chat (le streamer ne compte pas)
            ev = {"event": "yt_hello", "n": 1, "who": m["who"], "id": m["uid"] or m["who"]}
    elif kind in ("liveChatPaidMessageRenderer", "liveChatPaidStickerRenderer"):
        amount = _txt(r.get("purchaseAmountText"))[:30]
        m.update(kind="super", amount=amount, color=_color(r.get("bodyBackgroundColor") or r.get("backgroundColor")))
        if kind == "liveChatPaidStickerRenderer":
            m["sticker"] = True
        ev = {"event": "yt_super", "n": _amount(amount), "who": m["who"], "amount": amount, "message": _txt(r.get("message"))[:500]}
    elif kind == "liveChatMembershipItemRenderer":
        head = _txt(r.get("headerPrimaryText")) or _txt(r.get("headerSubtext"))
        m.update(kind="member", text=head[:200] or "Nouveau membre")
        ev = {"event": "yt_member", "n": 1, "who": m["who"]}
    elif kind == "liveChatSponsorshipsGiftPurchaseAnnouncementRenderer":
        h = ((r.get("header") or {}).get("liveChatSponsorshipsHeaderRenderer")) or {}
        text = _txt(h.get("primaryText"))
        nums = re.findall(r"\d+", text)
        n = int(nums[0]) if nums else 1
        m.update(kind="gift", who=_txt(h.get("authorName"))[:60] or m["who"], text=text[:200] or f"{n} abonnements offerts", n=n)
        ev = {"event": "yt_gift", "n": n, "who": m["who"]}
    elif kind == "liveChatViewerEngagementMessageRenderer":
        m.update(kind="sys", who="", runs=_runs(r.get("message")))
    else:
        return None
    return m, ev


class YouTube:
    def __init__(self, target, wanted, on_event):
        """target() → valeur "youtube" de config.json ; wanted() → True si une réaction YouTube est activée ;
        on_event(ev) → réactions."""
        self.target_fn, self.wanted_fn, self.on_event = target, wanted, on_event
        self.lock = threading.Lock()
        self.items, self.seq = [], 0
        self.watched = 0.0
        self.target = None
        self.video, self.title, self.live, self.connected, self.error = "", "", False, False, None
        self.checked = 0

    def start(self):
        threading.Thread(target=self._loop, daemon=True).start()

    def status(self):
        t = self._target()
        return {"configured": bool(t), "channel": t[1] if t and t[0] != "video" else "", "video": self.video,
                "title": self.title, "live": self.live, "connected": self.connected, "error": self.error,
                "checked": int(self.checked)}

    def messages(self, since):
        """Messages après `since` (numéro). Garde la lecture du chat en marche quelques secondes."""
        self.watched = time.monotonic()
        with self.lock:
            if since > self.seq or since < 0:
                since = 0
            new = [x for x in self.items if x["seq"] > since]
        st = self.status()
        st.update(seq=self.seq, items=new)
        return st

    def _target(self):
        try:
            return parse_target(self.target_fn())
        except ValueError:
            return None

    def _push(self, m):
        with self.lock:
            self.seq += 1
            m["seq"] = self.seq
            self.items = (self.items + [m])[-KEEP:]

    # ---- Fil de lecture ----
    def _needed(self):
        return time.monotonic() - self.watched < WATCH or bool(self.wanted_fn())

    def _loop(self):
        wait = 5
        while True:
            try:
                t = self._target()
                if t != self.target:
                    self.target, self.video, self.title, self.live, self.error, self.checked = t, "", "", False, None, 0
                if not t or not self._needed():
                    self.connected = False
                    time.sleep(2)
                    continue
                if time.time() - self.checked < (FIND_EVERY if not self.error else wait):
                    time.sleep(2)
                    continue
                self.checked = time.time()
                video = self._find(t)
                if video:
                    self._read(t, video)
                    wait = 5
            except YouTubeError as e:
                self.error, self.connected = str(e), False
                wait = min(300, wait * 2)
            except Exception as e:  # ce fil ne doit jamais s'arrêter
                self.error, self.connected = f"erreur : {e}", False
                wait = min(300, wait * 2)
            time.sleep(1)

    def _find(self, t):
        """Identifiant du live en cours, "" si la chaîne n'est pas en live."""
        if t[0] == "video":
            return t[1]
        url, html = _get(f"{BASE}/{t[1] if t[0] == 'handle' else 'channel/' + t[1]}/live")
        m = re.search(r'<link rel="canonical" href="[^"]*watch\?v=([\w-]{11})', html)
        live = m and ('"isLiveNow":true' in html or '"isLive":true' in html or '"isUpcoming":true' in html)
        self.error = None
        if not live:
            self.live, self.video, self.title = False, "", ""
            return ""
        t2 = re.search(r'<meta name="title" content="([^"]*)"', html)
        self.title = _unescape(t2.group(1))[:150] if t2 else ""
        return m.group(1)

    def _read(self, t, video):
        """Lit le chat de ce live jusqu'à ce qu'il se termine ou que la chaîne change."""
        _, html = _get(f"{BASE}/live_chat?v={video}&is_popout=1")
        data = _initial(html) or {}
        chat = (data.get("contents") or {}).get("liveChatRenderer")
        ver = re.search(r'"INNERTUBE_CLIENT_VERSION":"([^"]+)"', html)
        if not chat or not ver:
            self.live, self.video = False, ""
            if t[0] == "video":
                raise YouTubeError("ce live n'a pas de chat (terminé ou chat désactivé)")
            return
        cont = _all_messages(chat) or _next(chat.get("continuations"))[0]
        if not cont:
            return
        self.video, self.live, self.connected, self.error = video, True, True, None
        self._push({"kind": "sys", "who": "", "runs": [{"t": "Connecté au chat YouTube" + (f" : {self.title}" if self.title else "") + " ✓"}]})
        body = {"context": {"client": {"clientName": "WEB", "clientVersion": ver.group(1), "hl": "fr"}}, "continuation": cont}
        first, seen, since = True, set(), int(time.time() * 1000) - 10000
        while self._target() == t and self._needed():
            if first:  # messages déjà dans la page : affichés, sans lancer de réaction
                actions, delay, first = chat.get("actions") or [], 1, False
                self._actions(actions, seen, None)
                time.sleep(delay)
                continue
            else:
                _, raw = _get(f"{BASE}/youtubei/v1/live_chat/get_live_chat?prettyPrint=false", body)
                try:
                    res = (json.loads(raw).get("continuationContents") or {}).get("liveChatContinuation") or {}
                except ValueError:
                    raise YouTubeError("réponse de YouTube illisible")
                cont, ms = _next(res.get("continuations"))
                if not cont:  # live terminé
                    break
                body["continuation"] = cont
                actions, delay = res.get("actions") or [], min(5, max(2, ms / 1000))
            self._actions(actions, seen, since)
            time.sleep(delay)
        self.connected, self.live = False, False
        self.checked = time.time() - FIND_EVERY + 15  # le live a peut-être juste été relancé
        self._push({"kind": "sys", "who": "", "runs": [{"t": "Chat YouTube arrêté (fin du live ?)"}]})

    def _actions(self, actions, seen, since):
        """since = heure (ms) de la connexion : les événements plus anciens sont affichés sans lancer de réaction."""
        for a in actions:
            if not isinstance(a, dict):
                continue
            if "addChatItemAction" in a:
                got = parse_item((a["addChatItemAction"] or {}).get("item"))
                if not got:
                    continue
                m, ev = got
                key = m["yid"] if m["kind"] != "sys" else "sys:" + json.dumps(m["runs"])  # l'accueil de YouTube revient avec un autre id
                if key in seen:
                    continue
                if key:
                    seen.add(key)
                    if len(seen) > 5000:
                        seen.clear()
                self._push(m)
                old = since is None or m["ts"] < since
                if ev and (not old or ev["event"] == "yt_hello"):
                    try:
                        self.on_event({**ev, "old": True} if old else ev)
                    except Exception as e:
                        print(f"[youtube] réaction : {e}")
            for k in ("removeChatItemAction", "markChatItemAsDeletedAction"):
                if k in a:
                    self._push({"kind": "del", "yid": str((a[k] or {}).get("targetItemId") or "")[:120]})
            if "markChatItemsByAuthorAsDeletedAction" in a:
                self._push({"kind": "del", "uid": str((a["markChatItemsByAuthorAsDeletedAction"] or {}).get("externalChannelId") or "")[:40]})


def _next(conts):
    """Suite de la lecture → (jeton, délai en ms)."""
    for c in conts or []:
        for v in (c or {}).values():
            if isinstance(v, dict) and v.get("continuation"):
                return v["continuation"], int(v.get("timeoutMs") or 3000)
    return "", 0


def _all_messages(chat):
    """Choisit « Chat en direct » (tous les messages) plutôt que « Meilleur chat » (filtré par YouTube)."""
    try:
        sub = chat["header"]["liveChatHeaderRenderer"]["viewSelector"]["sortFilterSubMenuRenderer"]["subMenuItems"]
        return sub[-1]["continuation"]["reloadContinuationData"]["continuation"]
    except (KeyError, IndexError, TypeError):
        return ""


def _unescape(s):
    import html
    return html.unescape(s)
