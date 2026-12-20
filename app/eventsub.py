"""
Événements Twitch qui ne passent pas par le chat : follows et récompenses de points de chaîne (EventSub).

- Connexion WebSocket à Twitch (wss://eventsub.wss.twitch.tv/ws), écrite à la main (bibliothèque standard).
- Il faut le compte Twitch connecté dans ⚙️ (jeton du serveur, jamais envoyé au navigateur) :
  follows = streameur OU modérateur de la chaîne (moderator:read:followers),
  points de chaîne = compte du streameur uniquement (channel:read:redemptions).
- La connexion n'est ouverte que si quelque chose en a besoin (une réaction ou un objectif à l'écran).
Tests : STREAMDECK_TWITCH_EVENTSUB=ws://127.0.0.1:PORT/ws (faux serveur, sans chiffrement).
"""
import base64
import json
import os
import socket
import struct
import threading
import time
from urllib.parse import urlparse

URL = os.environ.get("STREAMDECK_TWITCH_EVENTSUB", "wss://eventsub.wss.twitch.tv/ws")
KINDS = {  # nos noms → abonnement EventSub (type, version)
    "follow": ("channel.follow", "2"),
    "points": ("channel.channel_points_custom_reward_redemption.add", "1"),
}


class WS:
    """Client WebSocket minimal (texte uniquement) : handshake, trames masquées, ping/pong, fragments."""

    def __init__(self, url, timeout=10):
        u = urlparse(url)
        port = u.port or (443 if u.scheme == "wss" else 80)
        sock = socket.create_connection((u.hostname, port), timeout=timeout)
        if u.scheme == "wss":
            import ssl
            sock = ssl.create_default_context().wrap_socket(sock, server_hostname=u.hostname)
        self.sock = sock
        key = base64.b64encode(os.urandom(16)).decode()
        path = (u.path or "/") + ("?" + u.query if u.query else "")
        sock.sendall((f"GET {path} HTTP/1.1\r\nHost: {u.hostname}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                      f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\nUser-Agent: StreamDeck-mobile\r\n\r\n").encode())
        head = b""
        while b"\r\n\r\n" not in head:
            chunk = sock.recv(4096)
            if not chunk or len(head) > 65536:
                raise OSError("réponse invalide de Twitch")
            head += chunk
        head, self.buf = head.split(b"\r\n\r\n", 1)
        if b" 101 " not in head.split(b"\r\n", 1)[0]:
            raise OSError("Twitch a refusé la connexion EventSub")

    def _exact(self, n):
        while len(self.buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise OSError("connexion fermée")
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def send(self, payload, opcode=0x1):
        data = payload.encode() if isinstance(payload, str) else payload
        mask = os.urandom(4)
        n = len(data)
        head = bytes([0x80 | opcode]) + (bytes([0x80 | n]) if n < 126 else bytes([0x80 | 126]) + struct.pack(">H", n)
                                         if n < 65536 else bytes([0x80 | 127]) + struct.pack(">Q", n))
        self.sock.sendall(head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def recv(self):
        """Un message texte complet (str), ou None si Twitch ferme. socket.timeout si rien n'arrive."""
        parts = []
        while True:
            b1, b2 = self._exact(2)
            op, n = b1 & 0x0F, b2 & 0x7F
            if n == 126:
                n = struct.unpack(">H", self._exact(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self._exact(8))[0]
            if n > 4_000_000:
                raise OSError("message trop gros")
            mask = self._exact(4) if b2 & 0x80 else None
            data = self._exact(n)
            if mask:
                data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
            if op == 0x9:
                self.send(data, 0xA)
                continue
            if op == 0xA:
                continue
            if op == 0x8:
                return None
            parts.append(data)
            if b1 & 0x80:
                return b"".join(parts).decode("utf-8", "replace")

    def close(self):
        try:
            self.send(b"", 0x8)
        except OSError:
            pass
        try:
            self.sock.close()
        except OSError:
            pass


def to_event(kind, ev):
    """Notification EventSub → événement des réactions."""
    who = str(ev.get("user_name") or ev.get("user_login") or "?").strip()[:40]
    if kind == "channel.follow":
        return {"event": "follow", "n": 1, "who": who, "id": str(ev.get("user_id") or ev.get("user_login") or "")}
    if kind == "channel.channel_points_custom_reward_redemption.add":
        rw = ev.get("reward") if isinstance(ev.get("reward"), dict) else {}
        try:
            cost = max(0, int(rw.get("cost") or 0))
        except (TypeError, ValueError):
            cost = 0
        return {"event": "points", "n": cost, "who": who, "reward": str(rw.get("title") or "")[:60],
                "message": str(ev.get("user_input") or "")[:500]}
    return None


class EventSub:
    def __init__(self, twitch, wanted, handle):
        """twitch : compte connecté (twitch.Twitch) ; wanted() → (chaîne, {"follow", "points"}) ; handle(événement)."""
        self.twitch, self.wanted, self.handle = twitch, wanted, handle
        self.connected, self.error, self.channel, self.kinds = False, None, "", set()
        self.problems = {}  # sorte → explication (ex. points de chaîne avec un compte modérateur)
        self.seen = []

    def start(self):
        threading.Thread(target=self._loop, daemon=True).start()

    def status(self):
        return {"connected": self.connected, "error": self.error, "kinds": sorted(self.kinds), "problems": self.problems}

    def _want(self):
        ch, kinds = self.wanted()
        kinds = {k for k in kinds or () if k in KINDS}
        if not self.twitch.data or not ch:
            return "", set()
        return str(ch).strip().lstrip("#@").lower(), kinds

    def _loop(self):
        wait = 3
        while True:
            try:
                ch, kinds = self._want()
                if not kinds:
                    self.connected, self.error, self.channel, self.kinds, self.problems = False, None, "", set(), {}
                    time.sleep(3)
                    continue
                if self._session(ch, kinds):
                    wait = 3
                    continue
            except Exception as e:  # ce fil ne doit jamais s'arrêter
                self.error = "Twitch (follows, points) injoignable" if isinstance(e, OSError) else str(e)[:200]
            self.connected = False
            time.sleep(wait)
            wait = min(120, wait * 2)

    def _subscribe(self, sid, ch, kinds):
        me = self.twitch.data["user_id"]
        bid = self.twitch.user_id(ch)
        problems, ok = {}, set()
        for k in sorted(kinds):
            if k == "points" and bid != me:
                problems[k] = "points de chaîne : il faut connecter le compte du streameur (pas un compte modérateur)"
                continue
            typ, ver = KINDS[k]
            cond = {"broadcaster_user_id": bid}
            if k == "follow":
                cond["moderator_user_id"] = me
            try:
                self.twitch._helix("POST", "/eventsub/subscriptions", body={
                    "type": typ, "version": ver, "condition": cond, "transport": {"method": "websocket", "session_id": sid}})
                ok.add(k)
            except Exception as e:  # noqa: BLE001  (TwitchError : on l'explique dans ⚙️ sans tout arrêter)
                msg = str(e)
                if "already exists" in msg.lower() or "409" in msg:
                    ok.add(k)
                    continue
                if "pas le droit" in msg and k == "follow":
                    msg = "follows : ton compte doit être le streameur ou modérateur de la chaîne"
                elif "autorisation manquante" in msg:
                    msg = ("follows" if k == "follow" else "points de chaîne") + " : déconnecte puis reconnecte ton compte Twitch (⚙️)"
                problems[k] = msg
        self.problems = problems
        if not ok:
            raise RuntimeError(next(iter(problems.values()), "abonnement refusé par Twitch"))

    def _session(self, ch, kinds, url=None):
        """Une connexion. True = à relancer tout de suite (réglages changés, reconnexion demandée par Twitch)."""
        ws = WS(url or URL)
        try:
            ws.sock.settimeout(15)
            msg = json.loads(ws.recv() or "{}")
            if (msg.get("metadata") or {}).get("message_type") != "session_welcome":
                raise OSError("Twitch n'a pas accueilli la connexion")
            sess = (msg.get("payload") or {}).get("session") or {}
            keep = int(sess.get("keepalive_timeout_seconds") or 10)
            if not url:  # après une reconnexion demandée par Twitch, les abonnements suivent tout seuls
                self._subscribe(sess.get("id"), ch, kinds)
            self.connected, self.error, self.channel, self.kinds = True, None, ch, kinds
            ws.sock.settimeout(2)
            heard = checked = time.monotonic()
            while True:
                now = time.monotonic()
                if now - checked > 3:
                    checked = now
                    if self._want() != (ch, kinds):
                        return True
                if now - heard > keep + 10:
                    raise OSError("plus de nouvelles de Twitch")
                try:
                    raw = ws.recv()
                except socket.timeout:
                    continue
                if raw is None:
                    raise OSError("Twitch a fermé la connexion")
                heard = time.monotonic()
                msg = json.loads(raw)
                meta, payload = msg.get("metadata") or {}, msg.get("payload") or {}
                typ = meta.get("message_type")
                if typ == "session_reconnect":
                    new = ((payload.get("session") or {}).get("reconnect_url") or "")
                    if new.startswith(("wss://", "ws://")):
                        ws.close()
                        return self._session(ch, kinds, new)
                    return True
                if typ == "revocation":
                    self.problems[(payload.get("subscription") or {}).get("type", "?")] = "autorisation retirée : reconnecte ton compte Twitch"
                if typ != "notification":
                    continue
                mid = meta.get("message_id")
                if mid in self.seen:
                    continue
                self.seen = (self.seen + [mid])[-200:]
                ev = to_event((payload.get("subscription") or {}).get("type"), payload.get("event") or {})
                if ev:
                    self.handle(ev)
        finally:
            ws.close()
            self.connected = False
