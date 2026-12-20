"""
Objectifs à l'écran : une barre « 12 / 20 subs » à mettre dans OBS (source navigateur, fond transparent).

- data/objectifs.json : {"goals": [{id, title, kind, target, count, color, on}]} (compteurs gardés entre deux lancements).
- kind : subs (subs + subs offerts), bits, follows (compte Twitch connecté), dons YouTube (Super Chat, montant),
  manual (seulement avec des boutons : action {"type": "goal", "id", "do": "add|set|reset", "n"}).
- Page : GET /objectif?k=<clé des alertes>&id=<objectif> (web/objectif.html), données : /objectif/poll?k=&id=.
"""
import json
import os
import re
import secrets
import threading

KINDS = {"subs": "subs", "bits": "bits", "follows": "follows", "yt_super": "Super Chat", "manual": "compteur manuel"}
MAX_GOALS = 10
SOURCE = "Objectif : {} (Stream Deck)"
COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
STYLES = ("barre", "fine", "neon")


def _int(v, lo, hi, default):
    try:
        v = int(float(v))
    except (TypeError, ValueError, OverflowError):
        return default
    return max(lo, min(hi, v))


def clean(data, old=None):
    """Objectif envoyé par la page → objectif enregistré (ValueError si invalide)."""
    if not isinstance(data, dict):
        raise ValueError("objectif invalide")
    title = str(data.get("title") or "").strip()[:60]
    if not title:
        raise ValueError("donne un titre à l'objectif (ex. Objectif subs)")
    kind = data.get("kind")
    if kind not in KINDS:
        raise ValueError("choisis ce que l'objectif compte")
    target = _int(data.get("target"), 1, 10_000_000, 0)
    if not target:
        raise ValueError("l'objectif doit être un nombre entre 1 et 10 000 000")
    color = data.get("color") if COLOR_RE.match(str(data.get("color") or "")) else "#9146ff"
    return {"id": (old or {}).get("id") or secrets.token_hex(4), "title": title, "kind": kind, "target": target,
            "count": _int(data.get("count", (old or {}).get("count", 0)), 0, 100_000_000, 0), "color": color,
            "style": data.get("style") if data.get("style") in STYLES else "barre",
            "on": data.get("on", (old or {}).get("on", True)) is not False}


class Goals:
    def __init__(self, path):
        self.path, self.lock, self.v = path, threading.Lock(), 0
        try:
            with open(path, encoding="utf-8") as f:
                d = json.load(f)
            self.goals = [g for g in d.get("goals") or [] if isinstance(g, dict) and g.get("id")][:MAX_GOALS]
        except (OSError, ValueError, AttributeError):
            self.goals = []

    def _save(self):
        self.v += 1
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"goals": self.goals}, f, ensure_ascii=False, indent=1)
        os.replace(tmp, self.path)

    def get(self, gid):
        return next((g for g in self.goals if g.get("id") == gid), None)

    def list(self):
        return [dict(g) for g in self.goals]

    def need(self):
        """Ce que les objectifs actifs demandent à Twitch : {"follow"} (EventSub), "chat" (subs, bits lus dans le chat)."""
        kinds = {g.get("kind") for g in self.goals if g.get("on", True)}
        return {"follow"} if "follows" in kinds else set(), bool(kinds & {"subs", "bits"}), "yt_super" in kinds

    def edit(self, req):
        """op : add {goal} | update {id, goal} | delete {id} | reset {id} | set {id, count} | toggle {id, on}."""
        op = req.get("op")
        with self.lock:
            if op == "add":
                if len(self.goals) >= MAX_GOALS:
                    raise ValueError(f"{MAX_GOALS} objectifs maximum")
                g = clean(req.get("goal"))
                self.goals.append(g)
            else:
                g = self.get(req.get("id"))
                if not g:
                    raise ValueError("objectif introuvable, recharge la page")
                if op == "update":
                    g.update(clean({**req.get("goal", {}), "count": (req.get("goal") or {}).get("count", g["count"])}, g))
                elif op == "delete":
                    self.goals.remove(g)
                elif op == "reset":
                    g["count"] = 0
                elif op == "set":
                    g["count"] = _int(req.get("count"), 0, 100_000_000, g["count"])
                elif op == "toggle":
                    g["on"] = bool(req.get("on"))
                else:
                    raise ValueError("opération inconnue")
            self._save()
            return g

    def count(self, ev):
        """Un événement du live fait avancer les objectifs qui le comptent."""
        e, n = ev.get("event"), ev.get("n") or 0
        add = {"subs": n if e in ("sub", "gift") else 0, "bits": n if e == "bits" else 0,
               "follows": 1 if e == "follow" else 0, "yt_super": n if e == "yt_super" else 0}
        with self.lock:
            hit = False
            for g in self.goals:
                if g.get("on", True) and add.get(g.get("kind")):
                    g["count"] = min(100_000_000, int(g.get("count") or 0) + int(add[g["kind"]]))
                    hit = True
            if hit:
                self._save()

    def act(self, a):
        """Action de bouton {"type": "goal", "id", "do": add|set|reset, "n"}."""
        g = self.get(a.get("id"))
        if not g:
            raise ValueError("objectif introuvable (supprimé ?) : modifie le bouton")
        do = a.get("do")
        n = _int(a.get("n"), -1_000_000, 1_000_000, 1)
        if do == "reset":
            return self.edit({"op": "reset", "id": g["id"]})
        if do == "set":
            return self.edit({"op": "set", "id": g["id"], "count": n})
        return self.edit({"op": "set", "id": g["id"], "count": max(0, int(g.get("count") or 0) + n)})

    def view(self, gid):
        g = self.get(gid)
        if not g:
            return None
        return {"title": g["title"], "count": g["count"], "target": g["target"], "color": g["color"], "kind": g["kind"],
                "style": g.get("style", "barre"), "on": g.get("on", True), "v": self.v}


def clean_action(a):
    if a.get("do") not in ("add", "set", "reset"):
        raise ValueError("action d'objectif inconnue")
    if not re.match(r"^[0-9a-f]{8}$", str(a.get("id") or "")):
        raise ValueError("choisis l'objectif")
    out = {"type": "goal", "id": a["id"], "do": a["do"]}
    if a["do"] != "reset":
        out["n"] = _int(a.get("n"), -1_000_000, 1_000_000, 1)
    return out


def obs_add(request, name, url, source=None, width=900, height=170):
    """Ajoute (ou met à jour) une source navigateur (objectif, chat à l'écran…) dans la scène affichée. Renvoie la scène."""
    src = (source or SOURCE.format(name))[:100]
    exists = any(i.get("inputName") == src for i in request("GetInputList").get("inputs", []))
    settings = {"url": url, "width": width, "height": height, "shutdown": False, "restart_when_active": False, "css": ""}
    scene = request("GetCurrentProgramScene").get("currentProgramSceneName") or ""
    if exists:
        request("SetInputSettings", {"inputName": src, "inputSettings": settings, "overlay": True})
    else:
        if not scene:
            raise ValueError("aucune scène affichée dans OBS")
        request("CreateInput", {"sceneName": scene, "inputName": src, "inputKind": "browser_source",
                                "inputSettings": settings, "sceneItemEnabled": True})
    return scene, exists
