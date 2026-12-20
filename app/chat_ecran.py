"""Chat à l'écran pour OBS : page web/chat-ecran.html (source navigateur transparente), Twitch, YouTube ou les deux.

config.json « chat_ecran » : {src twitch|youtube|both, size (px), max (messages), fade (s, 0 = jamais), badges, bg none|dark,
anim, color (pseudos : twitch = couleur du pseudo, sinon #rrggbb), hide (pseudos masqués : bots…), cmds (masquer les !commandes)}.
"""
import re

SOURCE = "Chat à l'écran (Stream Deck)"
SRC = ("twitch", "youtube", "both")
DEFAULT = {"src": "twitch", "size": 22, "max": 12, "fade": 0, "badges": True, "bg": "dark", "anim": True, "color": "twitch",
           "hide": "nightbot, streamelements, streamlabs, moobot, fossabot, wizebot", "cmds": True}
COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


def _int(v, lo, hi, d):
    try:
        return max(lo, min(hi, int(v)))
    except (TypeError, ValueError):
        return d


def clean(c):
    c = c if isinstance(c, dict) else {}
    out = dict(DEFAULT)
    out["src"] = c.get("src") if c.get("src") in SRC else DEFAULT["src"]
    out["size"] = _int(c.get("size"), 12, 60, DEFAULT["size"])
    out["max"] = _int(c.get("max"), 3, 50, DEFAULT["max"])
    out["fade"] = _int(c.get("fade"), 0, 600, DEFAULT["fade"])
    out["bg"] = c.get("bg") if c.get("bg") in ("none", "dark") else DEFAULT["bg"]
    for k in ("badges", "anim", "cmds"):
        out[k] = bool(c.get(k, DEFAULT[k]))
    col = str(c.get("color") or "twitch")
    out["color"] = col if col == "twitch" or COLOR_RE.match(col) else "twitch"
    hide = [w.strip().lstrip("@").lower() for w in str(c.get("hide", DEFAULT["hide"]) or "").split(",")]
    out["hide"] = ", ".join(w for w in hide if re.match(r"^[\w.-]{1,40}$", w))[:500]
    return out
