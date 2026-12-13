"""
Sauvegarder et restaurer ses réglages (boutons, affichage, sons, et au choix les connexions avec leurs mots de passe).
Uniquement depuis le PC du serveur. Les mots de passe ne passent jamais par le navigateur : le serveur écrit le fichier
dans data/sauvegardes/ et ouvre le dossier.
"""
import io
import json
import os
import re
import time
import zipfile

import sons

FILE_RE = re.compile(r"^(mes-reglages|reglages|avant-restauration)-[\w\-]{1,40}\.zip$")
PRIVATE = ("token", "obs", "streamlabs", "logiciel", "twitch_client_id")  # absents d'une sauvegarde sans connexions
CONNECTIONS = ("obs", "streamlabs", "logiciel", "twitch_client_id")
MAX_ZIP = 350 * 1024 * 1024
MAX_JSON = 5 * 1024 * 1024


def _load(path):
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else None
    except (OSError, ValueError):
        return None


def folder(data_dir):
    return os.path.join(data_dir, "sauvegardes")


def create(data_dir, secrets, kind="mes-reglages"):
    """Crée la sauvegarde et renvoie son chemin."""
    cfg = _load(os.path.join(data_dir, "config.json"))
    if not cfg:
        raise ValueError("config.json illisible")
    if not secrets:
        cfg = {k: v for k, v in cfg.items() if k not in PRIVATE}
    os.makedirs(folder(data_dir), exist_ok=True)
    path = os.path.join(folder(data_dir), f"{kind}-{time.strftime('%Y-%m-%d_%Hh%Mm%S')}.zip")
    with zipfile.ZipFile(path + ".tmp", "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("config.json", json.dumps(cfg, indent=2, ensure_ascii=False))
        for n in ("affichage.json",) + (("twitch.json", "hue.json", "tuya.json") if secrets else ()):
            if os.path.isfile(os.path.join(data_dir, n)):
                z.write(os.path.join(data_dir, n), n)
        lib = sons.Sounds(os.path.join(data_dir, "sons"))
        for n in lib.list():
            z.write(lib.path(n), "sons/" + n)
    os.replace(path + ".tmp", path)
    if kind == "avant-restauration":
        for old in sorted(n for n in os.listdir(folder(data_dir)) if n.startswith(kind))[:-3]:
            os.remove(os.path.join(folder(data_dir), old))
    return path


def listing(data_dir):
    out = []
    try:
        for n in os.listdir(folder(data_dir)):
            if FILE_RE.match(n):
                st = os.stat(os.path.join(folder(data_dir), n))
                out.append({"name": n, "time": int(st.st_mtime), "size": st.st_size})
    except OSError:
        pass
    return sorted(out, key=lambda x: -x["time"])[:20]


def _actions(o):
    """Toutes les actions, y compris celles des boutons à plusieurs actions et des minuteurs."""
    if isinstance(o, dict):
        if isinstance(o.get("type"), str):
            yield o
        for v in o.values():
            yield from _actions(v)
    elif isinstance(o, list):
        for v in o:
            yield from _actions(v)


def read(data):
    """Vérifie une sauvegarde. Renvoie (contenu, résumé à montrer avant de restaurer)."""
    if len(data) > MAX_ZIP:
        raise ValueError("fichier trop gros")
    found, sounds, total = {}, {}, 0
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            for i in z.infolist():
                n = i.filename
                total += i.file_size
                if total > MAX_ZIP:
                    raise ValueError("sauvegarde trop grosse")
                if n in ("config.json", "affichage.json", "twitch.json", "hue.json", "tuya.json") and i.file_size <= MAX_JSON:
                    found[n] = json.loads(z.read(i).decode("utf-8"))
                elif n.startswith("sons/") and sons.valid_name(n[5:]) and i.file_size <= sons.MAX_FILE:
                    content = z.read(i)
                    if sons.looks_like_audio(content, n):
                        sounds[n[5:]] = content
    except Exception as e:
        raise ValueError("ce fichier n'est pas une sauvegarde du Stream Deck, ou il est abîmé") from e
    cfg = found.get("config.json")
    pages = cfg.get("pages") if isinstance(cfg, dict) else None
    ok = isinstance(pages, list) and pages and all(
        isinstance(p, dict) and isinstance(p.get("buttons", []), list)
        and all(isinstance(b, dict) for b in p.get("buttons", [])) for p in pages)
    if not ok or not all(isinstance(v, dict) for v in found.values()):
        raise ValueError("ce fichier n'est pas une sauvegarde du Stream Deck")
    programs = [str(a.get("path") or a.get("command") or "")[:120] for a in _actions([pages, cfg.get("evenements")]) if a.get("type") in ("launch", "cmd")]
    return (found, sounds), {"pages": [str(p.get("name") or "?")[:30] for p in pages][:30],
                             "buttons": sum(len(p.get("buttons", [])) for p in pages), "sounds": len(sounds),
                             "connections": isinstance(cfg.get("obs"), dict) or isinstance(cfg.get("streamlabs"), dict),
                             "programs": programs[:30]}


def restore(data_dir, content, write):
    """Remplace les réglages (write = écriture atomique d'un JSON). Le code d'accès et le port de ce PC sont gardés."""
    found, sounds = content
    cur = _load(os.path.join(data_dir, "config.json")) or {}
    create(data_dir, True, "avant-restauration")
    cfg = dict(found["config.json"])
    for k in ("token", "port"):
        cfg.pop(k, None)
        if k in cur:
            cfg[k] = cur[k]
    if not any(isinstance(cfg.get(k), dict) for k in ("obs", "streamlabs")):  # sauvegarde sans connexions
        for k in CONNECTIONS:
            cfg.pop(k, None)
            if k in cur:
                cfg[k] = cur[k]
    cfg.pop("premier_lancement", None)
    os.makedirs(os.path.join(data_dir, "sons"), exist_ok=True)
    for n, b in sounds.items():
        with open(os.path.join(data_dir, "sons", n), "wb") as f:
            f.write(b)
    for n in ("affichage.json", "twitch.json", "hue.json", "tuya.json"):
        if n in found:
            write(os.path.join(data_dir, n), found[n])
    write(os.path.join(data_dir, "config.json"), cfg)
