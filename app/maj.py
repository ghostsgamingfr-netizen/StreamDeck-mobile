"""
Mise à jour du programme à partir d'un zip créé par app/outils/paquet.py (⚙️ › Mise à jour, depuis le PC uniquement).
Le dossier data/ (réglages de la personne) n'est JAMAIS modifié par le zip ; avant de remplacer quoi que ce soit,
l'ancienne version et les réglages sont sauvegardés dans data/sauvegardes/.

  check(contenu du zip) → vérifie tout et garde la version en attente
  apply()               → sauvegarde, remplace les fichiers (tout ou rien) ; le serveur redémarre ensuite

Online : regarde si une version plus récente est publiée sur GitHub (Releases de REPO) et la télécharge. Elle passe
ensuite par les mêmes vérifications. Rien n'est installé sans un clic de la personne.
"""
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import zipfile

APP = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(APP)
TOP = "StreamDeck-mobile/"
MAX_ZIP = 50 * 1024 * 1024        # taille du zip
MAX_TOTAL = 200 * 1024 * 1024     # taille une fois décompressé
NEEDED = ("app/server.py", "app/maj.py", "app/version.txt", "app/web/index.html", "app/config.exemple.json")
VERSION_RE = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$")
NUMBER_RE = re.compile(r"^\d{1,3}(\.\d{1,3}){1,2}$")
PART_RE = re.compile(r"^[^\\/:*?\"<>|\x00-\x1f]+(?<![. ])$")
KEEP = 3                          # nombre de sauvegardes gardées
REPO = "ghostsgamingfr-netizen/StreamDeck-mobile"                         # dépôt GitHub des mises à jour, « compte/depot » ("" = pas de mise à jour en ligne)
GH_API = os.environ.get("STREAMDECK_GITHUB_API", "https://api.github.com")  # remplaçables pour les tests
GH_WEB = os.environ.get("STREAMDECK_GITHUB_WEB", "https://github.com")
TAG_RE = re.compile(r"^v(\d{4})\.(\d{2})\.(\d{2})-(\d{2})(\d{2})$")
EVERY = 6 * 3600                  # s entre deux recherches automatiques


class UpdateError(Exception):
    pass


def version():
    """Version du programme (date de création du paquet), "" si inconnue."""
    try:
        with open(os.path.join(APP, "version.txt"), encoding="utf-8") as f:
            v = f.read().strip()
        return v if VERSION_RE.match(v) else ""
    except (OSError, ValueError):
        return ""


def number(text=None):
    """Numéro montré aux gens (« 1.3 », dans app/numero.txt), "" si absent. La date de version.txt reste le repère technique :
    c'est elle que comparent toutes les versions déjà installées."""
    try:
        if text is None:
            with open(os.path.join(APP, "numero.txt"), encoding="utf-8") as f:
                text = f.read()
        return text.strip() if NUMBER_RE.match(text.strip()) else ""
    except (OSError, ValueError):
        return ""


def read_zip(data):
    """Contenu du paquet {chemin relatif: octets}. Refuse tout ce qui sortirait du programme ou toucherait à data/."""
    if len(data) > MAX_ZIP:
        raise UpdateError("fichier trop gros pour être une mise à jour du Stream Deck")
    files, total = {}, 0
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            infos = [i for i in z.infolist() if not i.is_dir()]
            if not any(i.filename == TOP + "app/server.py" for i in infos):
                raise UpdateError("ce zip n'est pas une version du Stream Deck (choisis le fichier StreamDeck-mobile-….zip)")
            for i in infos:
                rel = i.filename[len(TOP):] if i.filename.startswith(TOP) else ""
                parts = rel.split("/")
                if not all(PART_RE.match(p) for p in parts) or (len(parts) > 1 and parts[0] != "app"):
                    raise UpdateError(f"zip refusé : fichier inattendu ({i.filename[:80]})")
                total += i.file_size
                if total > MAX_TOTAL:
                    raise UpdateError("zip refusé : contenu trop gros")
                files[rel] = z.read(i)
    except (zipfile.BadZipFile, zipfile.LargeZipFile, RuntimeError, NotImplementedError, EOFError, ValueError, OSError) as e:
        raise UpdateError("ce fichier est abîmé ou n'est pas un zip : télécharge-le à nouveau") from e
    except Exception as e:
        if isinstance(e, UpdateError):
            raise
        raise UpdateError("ce zip est illisible : télécharge-le à nouveau") from e
    if any(n not in files for n in NEEDED):
        raise UpdateError("cette version est trop ancienne pour être installée d'ici (ou le zip est incomplet)")
    return files


def check_files(files):
    """La nouvelle version est-elle utilisable avec le Python de ce PC ? Renvoie son numéro."""
    ver = files["app/version.txt"].decode("utf-8", "replace").strip()
    if not VERSION_RE.match(ver):
        raise UpdateError("numéro de version illisible dans le zip")
    try:
        json.loads(files["app/config.exemple.json"].decode("utf-8"))
        for name, content in files.items():
            if name.endswith(".py"):
                compile(content, name, "exec")
    except (SyntaxError, ValueError) as e:
        raise UpdateError(f"cette version ne marche pas avec le Python de ce PC ({sys.version.split()[0]}) ou est abîmée : {e}")
    # Démarrage à blanc, dans un dossier temporaire : charge les modules puis s'arrête
    tmp = tempfile.mkdtemp(prefix="streamdeck-maj-")
    try:
        for name, content in files.items():
            if name.startswith("app/"):
                _write(os.path.join(tmp, *name.split("/")), content)
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        r = subprocess.run([sys.executable, os.path.join(tmp, "app", "server.py"), "--verifier"], cwd=tmp, timeout=30,
                           stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, creationflags=flags)
        if r.returncode != 0:
            print("  Mise à jour refusée, la nouvelle version ne démarre pas :\n" + r.stdout.decode("utf-8", "replace")[-2000:])
            raise UpdateError("la nouvelle version ne démarre pas sur ce PC : rien n'a été changé (détails dans le journal)")
    except subprocess.TimeoutExpired:
        raise UpdateError("la nouvelle version ne répond pas : rien n'a été changé")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return ver


def _write(path, content):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".maj.tmp"
    try:
        with open(tmp, "wb") as f:
            f.write(content)
        os.replace(tmp, path)
    except OSError:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def _read(path):
    try:
        with open(path, "rb") as f:
            return f.read()
    except FileNotFoundError:
        return None


def installed():
    """Fichiers du programme installé (chemins relatifs, comme dans le zip)."""
    out = [n for n in ("Lancer.bat", "LISEZMOI.md") if os.path.isfile(os.path.join(ROOT, n))]
    for base, dirs, names in os.walk(APP):
        dirs[:] = [d for d in dirs if d != "__pycache__"]
        out += [os.path.relpath(os.path.join(base, n), ROOT).replace(os.sep, "/") for n in names if not n.endswith((".pyc", ".tmp"))]
    return out


def backup(data_dir):
    """Sauvegarde le programme (zip réinstallable depuis ⚙️) et les réglages. Garde les dernières seulement."""
    folder = os.path.join(data_dir, "sauvegardes")
    os.makedirs(folder, exist_ok=True)
    stamp = time.strftime("%Y-%m-%d_%Hh%Mm%S")
    with zipfile.ZipFile(os.path.join(folder, f"programme-{stamp}.zip"), "w", zipfile.ZIP_DEFLATED) as z:
        for rel in installed():
            z.write(os.path.join(ROOT, *rel.split("/")), TOP + rel)
    with zipfile.ZipFile(os.path.join(folder, f"reglages-{stamp}.zip"), "w", zipfile.ZIP_DEFLATED) as z:
        for n in os.listdir(data_dir):
            if n.endswith(".json"):
                z.write(os.path.join(data_dir, n), n)
    for kind in ("programme-", "reglages-"):
        for old in sorted(n for n in os.listdir(folder) if n.startswith(kind) and n.endswith(".zip"))[:-KEEP]:
            try:
                os.remove(os.path.join(folder, old))
            except OSError:
                pass


def install(files):
    """Remplace les fichiers du programme. En cas d'échec, remet tout comme avant."""
    done = []  # (chemin, ancien contenu ou None)
    path = lambda rel: os.path.join(ROOT, *rel.split("/"))
    try:
        for rel in sorted(files):
            old = _read(path(rel))
            if old == files[rel]:
                continue
            try:
                _write(path(rel), files[rel])
            except OSError:
                if "/" in rel:
                    raise
                print(f"  Mise à jour : {rel} n'a pas pu être remplacé, l'ancien est gardé (antivirus ?)")
                continue
            done.append((rel, old))
        for rel in installed():  # fichiers qui n'existent plus dans la nouvelle version
            if rel.startswith("app/") and rel not in files:
                old = _read(path(rel))
                os.remove(path(rel))
                done.append((rel, old))
    except OSError as e:
        for rel, old in reversed(done):
            try:
                if old is None:
                    os.remove(path(rel))
                else:
                    _write(path(rel), old)
            except OSError as e2:
                print(f"  Mise à jour : impossible de remettre {rel} : {e2}")
        raise UpdateError(f"impossible de remplacer les fichiers, l'ancienne version a été remise : {e}")


def tag_to_version(tag):
    """« v2026.12.12-2104 » → « 2026-12-12 21:04 », "" si ce n'est pas une de nos versions."""
    m = TAG_RE.match(str(tag or ""))
    return "{}-{}-{} {}:{}".format(*m.groups()) if m else ""


def _get(url, limit, timeout=15):
    req = urllib.request.Request(url, headers={"User-Agent": "streamdeck-mobile", "Accept": "application/vnd.github+json, */*"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = r.read(limit + 1)
    if len(data) > limit:
        raise UpdateError("réponse trop grosse")
    return data


class Online:
    def __init__(self, current, enabled, repo=None):
        self.current = current
        self.enabled = enabled    # fonction : recherche automatique activée ?
        self.repo = os.environ.get("STREAMDECK_GITHUB_REPO", REPO) if repo is None else repo
        self.latest = None        # {"version", "notes", "url", "sha256"} si une version plus récente existe

    def check(self):
        """Demande à GitHub la dernière version publiée. Renvoie self.latest (None = déjà à jour)."""
        if not self.repo:
            raise UpdateError("les mises à jour en ligne ne sont pas configurées dans cette version")
        try:
            d = json.loads(_get(f"{GH_API}/repos/{self.repo}/releases/latest", 2_000_000).decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code == 404:
                self.latest = None  # rien de publié pour l'instant
                return None
            raise UpdateError("GitHub est très sollicité, réessaie dans une heure" if e.code in (403, 429)
                              else f"GitHub a répondu une erreur ({e.code}), réessaie plus tard") from e
        except (OSError, ValueError) as e:
            raise UpdateError("impossible de joindre GitHub : vérifie la connexion Internet du PC") from e
        ver = tag_to_version(d.get("tag_name"))
        base = f"{GH_WEB}/{self.repo}/releases/download/"
        asset = next((a for a in d.get("assets") or [] if str(a.get("name", "")).startswith("StreamDeck-mobile")
                      and str(a.get("name")).endswith(".zip") and str(a.get("browser_download_url", "")).startswith(base)), None)
        m = re.match(r"^sha256:([0-9a-f]{64})$", str((asset or {}).get("digest") or ""))
        if ver and asset and m and ver > self.current:
            n = re.search(r"\bV(\d{1,3}(?:\.\d{1,3}){1,2})\b", str(d.get("name") or ""))
            self.latest = {"version": ver, "number": n.group(1) if n else "", "notes": str(d.get("body") or "").strip()[:2000],
                           "url": asset["browser_download_url"], "sha256": m.group(1)}
        else:
            self.latest = None
        return self.latest

    def download(self):
        new = self.latest or self.check()
        if not new:
            raise UpdateError("tu as déjà la dernière version")
        try:
            data = _get(new["url"], MAX_ZIP, timeout=30)
        except OSError as e:
            raise UpdateError("téléchargement impossible : vérifie la connexion Internet du PC") from e
        if hashlib.sha256(data).hexdigest() != new["sha256"]:
            raise UpdateError("fichier téléchargé incomplet ou modifié : rien n'a été changé, réessaie")
        return new["version"], data

    def view(self):
        n = self.latest
        return {"online": bool(self.repo), "auto": bool(self.enabled()),
                "version": n["version"] if n else None, "number": n["number"] if n else "", "notes": n["notes"] if n else ""}

    def watch(self, on_new):
        """Recherche automatique en arrière-plan ; on_new(version) une seule fois par version."""
        def loop():
            seen = None
            time.sleep(15)
            while True:
                if self.repo and self.enabled():
                    try:
                        n = self.check()
                        if n and n["version"] != seen:
                            seen = n["version"]
                            on_new(seen)
                    except Exception as e:  # pas d'Internet, etc. : on réessaiera, sans déranger
                        print(f"  Recherche de mise à jour : {e}")
                time.sleep(EVERY)

        threading.Thread(target=loop, daemon=True).start()


class Updater:
    def __init__(self, data_dir):
        self.data_dir = data_dir
        self.lock = threading.Lock()
        self.pending = None

    def check(self, data, current):
        files = read_zip(data)
        ver = check_files(files)
        with self.lock:
            self.pending = (ver, files)
        return {"version": ver, "number": number(files.get("app/numero.txt", b"").decode("utf-8", "replace")), "current": current,
                "kind": "new" if not current or ver > current else "same" if ver == current else "old"}

    def apply(self, ver):
        with self.lock:
            if not self.pending or self.pending[0] != ver:
                raise UpdateError("choisis d'abord le fichier de mise à jour")
            try:
                backup(self.data_dir)
            except OSError as e:
                raise UpdateError(f"sauvegarde impossible, rien n'a été changé : {e}")
            install(self.pending[1])
            self.pending = None
