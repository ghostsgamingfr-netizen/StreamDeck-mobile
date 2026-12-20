"""
Prépare une version à donner : dist/StreamDeck-mobile-V1.3.zip (numéro lu dans app/numero.txt)
Contient le programme (app/), les lanceurs et la doc, mais JAMAIS le dossier data/ (ta config, ton mot de passe OBS,
ton code d'accès, ton compte Twitch). Par sécurité, le script vérifie aussi qu'aucun de tes secrets ne s'est glissé
dans les fichiers du paquet.
Il met aussi à jour la version de Python que Lancer.bat propose d'installer (dernière version stable de winget).
Lance :  python app/outils/paquet.py        (--sans-internet pour ne pas vérifier la version de Python)
"""
import json
import os
import re
import sys
import time
import zipfile


def _fix_ssl_dlls():
    """Comme dans server.py : Anaconda hors de son environnement ne trouve pas libssl (Library\\bin)."""
    if os.name != "nt":
        return
    try:
        import ssl  # noqa: F401
        return
    except ImportError:
        pass
    for base in {sys.prefix, sys.base_prefix, os.path.dirname(sys.executable)}:
        d = os.path.join(base, "Library", "bin")
        if os.path.isdir(d):
            os.environ["PATH"] = d + os.pathsep + os.environ.get("PATH", "")
            try:
                os.add_dll_directory(d)
            except (AttributeError, OSError):
                pass


_fix_ssl_dlls()
import urllib.request  # noqa: E402

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(APP)
DIST = os.path.join(ROOT, "dist")
TOP_FILES = ["Lancer.bat", "LISEZMOI.md"]
SKIP_DIRS = {"__pycache__"}
SKIP_EXT = {".pyc", ".tmp"}


def secrets_to_check():
    """Valeurs personnelles qui ne doivent apparaître dans aucun fichier du paquet."""
    found = []
    try:  # clé secrète des codes d'activation (dev/codes.py), rangée hors du dépôt
        with open(os.path.join(os.path.dirname(ROOT), "cles-codes", "cle-secrete.txt"), encoding="utf-8") as f:
            found.append(f.read().split("clé :")[-1].strip())
    except OSError:
        pass
    try:  # adresse secrète du webhook Discord des annonces (dev/annonce_discord.py), hors du dépôt
        with open(os.path.join(os.path.dirname(ROOT), "cles-codes", "discord-webhook.txt"), encoding="utf-8") as f:
            found.append(f.read().strip().rsplit("/", 1)[-1])
    except OSError:
        pass
    try:  # Access ID / Secret Tuya mémorisés (chiffrés dans data/tuya-compte.json)
        sys.path.insert(0, os.path.join(ROOT, "app"))
        import tuya
        found += list(tuya.Lamps(os.path.join(ROOT, "data", "tuya.json")).account() or ())
    except Exception:
        pass
    try:
        with open(os.path.join(ROOT, "data", "config.json"), encoding="utf-8") as f:
            cfg = json.load(f)
    except (OSError, ValueError):
        return found
    for v in (cfg.get("token"), (cfg.get("obs") or {}).get("password"), (cfg.get("streamlabs") or {}).get("token"),
              (cfg.get("obs") or {}).get("host"), cfg.get("twitch")):
        if v and len(str(v)) >= 4 and str(v) not in ("127.0.0.1", "localhost"):
            found.append(str(v))
    try:
        with open(os.path.join(ROOT, "data", "twitch.json"), encoding="utf-8") as f:
            tw = json.load(f)
        found += [str(tw[k]) for k in ("access_token", "refresh_token", "login") if tw.get(k)]
    except (OSError, ValueError):
        pass
    try:
        with open(os.path.join(ROOT, "data", "affichage.json"), encoding="utf-8") as f:
            ui = json.load(f)
        chans = [ui.get("channel")] + [p.get("ch") for c in ui.get("columns") or [] for p in c.get("panels") or []]
        found += [str(c) for c in set(chans) if c and len(str(c)) >= 4]
    except (OSError, ValueError, AttributeError):
        pass
    try:
        with open(os.path.join(ROOT, "data", "hue.json"), encoding="utf-8") as f:
            hue = json.load(f)
        found += [str(hue[k]) for k in ("key", "id", "host") if hue.get(k)]
    except (OSError, ValueError):
        pass
    try:
        with open(os.path.join(ROOT, "data", "tuya.json"), encoding="utf-8") as f:
            found += [str(v) for u, x in json.load(f).items() for v in (u, x.get("key"), x.get("id")) if v]
    except (OSError, ValueError, AttributeError):
        pass
    return found


def files():
    for name in TOP_FILES:
        yield os.path.join(ROOT, name), name
    for base, dirs, names in os.walk(APP):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for n in names:
            if os.path.splitext(n)[1] in SKIP_EXT:
                continue
            full = os.path.join(base, n)
            yield full, os.path.relpath(full, ROOT).replace(os.sep, "/")


WINGET_PY = "https://api.github.com/repos/microsoft/winget-pkgs/contents/manifests/p/Python/Python/3"


def _github_dirs(url):
    req = urllib.request.Request(url, headers={"User-Agent": "streamdeck-mobile-paquet", "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=15) as r:
        return [e["name"] for e in json.load(r) if isinstance(e, dict) and e.get("type") == "dir"]


def latest_stable_python():
    """Dernière version 3.X de Python STABLE disponible dans winget (ni alpha, ni bêta, ni RC), ex. "3.15".
    Lu dans le catalogue officiel de winget (github.com/microsoft/winget-pkgs). None si Internet ne répond pas."""
    minors = sorted((int(n) for n in _github_dirs(WINGET_PY) if n.isdigit()), reverse=True)
    for m in minors[:4]:
        if any(re.fullmatch(r"3\.\d+\.\d+", v) for v in _github_dirs(f"{WINGET_PY}/{m}")):
            return f"3.{m}"
    return None


def update_launcher_python():
    """Met à jour `set "PYVER=3.X"` dans Lancer.bat avec la dernière version stable (le .bat, lui, reste sans
    recherche en ligne : Avast mettait en quarantaine une version qui interrogeait winget en boucle)."""
    path = os.path.join(ROOT, "Lancer.bat")
    with open(path, "rb") as f:
        data = f.read()
    m = re.search(rb'set "PYVER=(3\.\d+)"', data)
    if not m:
        print("Lancer.bat : ligne PYVER introuvable, version de Python inchangée.")
        return
    try:
        ver = latest_stable_python()
    except (OSError, ValueError, KeyError) as e:
        print(f"Version de Python : vérification impossible ({e}), on garde {m.group(1).decode()}.")
        return
    if not ver:
        print(f"Version de Python : rien trouvé, on garde {m.group(1).decode()}.")
    elif ver.encode() == m.group(1):
        print(f"Version de Python proposée par Lancer.bat : {ver} (déjà la dernière stable).")
    else:
        with open(path, "wb") as f:
            f.write(data[:m.start(1)] + ver.encode() + data[m.end(1):])
        print(f"Version de Python proposée par Lancer.bat : {m.group(1).decode()} → {ver} (dernière stable).")


def number():
    """Numéro montré aux gens (app/numero.txt, à changer à la main ou avec publier.py --numero)."""
    try:
        with open(os.path.join(APP, "numero.txt"), encoding="utf-8") as f:
            n = f.read().strip()
    except OSError:
        return ""
    return n if re.fullmatch(r"\d{1,3}(\.\d{1,3}){1,2}", n) else ""


def write_version():
    """Repère technique = date du paquet. Sert à ⚙️ › Mise à jour chez les gens qui ont déjà le programme."""
    ver = time.strftime("%Y-%m-%d %H:%M")
    with open(os.path.join(APP, "version.txt"), "w", encoding="utf-8") as f:
        f.write(ver + "\n")
    print(f"Version : V{number() or '?'} ({ver})")


def main():
    write_version()
    if "--sans-internet" not in sys.argv:
        update_launcher_python()
    bad = secrets_to_check()
    problems = []
    entries = list(files())
    for full, rel in entries:
        if not os.path.isfile(full):
            problems.append(f"fichier manquant : {rel}")
            continue
        with open(full, "rb") as f:
            content = f.read()
        for s in bad:
            if s.encode("utf-8") in content:
                problems.append(f"{rel} contient une info personnelle (« {s[:2]}… »)")
    if problems:
        print("Paquet NON créé :")
        for p in problems:
            print("  -", p)
        sys.exit(1)
    os.makedirs(DIST, exist_ok=True)
    out = os.path.join(DIST, f"StreamDeck-mobile-{'V' + number() if number() else time.strftime('%Y-%m-%d')}.zip")
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for full, rel in entries:
            z.write(full, "StreamDeck-mobile/" + rel)
    print(f"Paquet créé : {out} ({len(entries)} fichiers, sans le dossier data/)")


if __name__ == "__main__":
    main()
