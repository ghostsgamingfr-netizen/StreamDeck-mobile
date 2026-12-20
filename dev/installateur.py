"""Fabrique l'installateur Windows : dist/StreamDeck-mobile-Setup-V<numéro>.exe

Contenu : Python « embarqué » officiel de python.org (signé par la Python Software Foundation) + app/ + LISEZMOI.md,
empaquetés par Inno Setup 6 (gratuit, https://jrsoftware.org). Installation SANS droits administrateur dans
%LOCALAPPDATA%\\Programs, raccourcis, désinstallation propre ; data/ (réglages) est gardé à la désinstallation.

Pourquoi pas PyInstaller / Nuitka : leurs .exe font partie des plus souvent bloqués à tort par les antivirus.
Ici, tout ce qui s'exécute est signé (python.exe / pythonw.exe de la PSF) ou est un installateur Inno Setup classique.

Utilisation :  python dev/installateur.py [--beta]
  --beta : nom et dossier séparés (« Stream Deck mobile (bêta) »), pour tester sans toucher à une installation existante.
Il faut Inno Setup 6 (winget install --id JRSoftware.InnoSetup --exact --source winget).
"""
import hashlib
import os
import shutil
import subprocess
import sys
import urllib.request
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "app", "outils"))
import paquet  # noqa: E402  (liste des fichiers + recherche des infos personnelles)

PY_VERSION = "3.15.3"   # Python embarqué livré dans l'installateur (dernière version stable testée)
PY_SHA256 = "7a81e95e5d28752c0a22b3eb6511738ce22749c78d58785bcd41678477b1be50"  # empreinte du zip officiel
PY_URL = f"https://www.python.org/ftp/python/{PY_VERSION}/python-{PY_VERSION}-embed-amd64.zip"
DIST = os.path.join(ROOT, "dist")
CACHE = os.path.join(DIST, "cache")
STAGE = os.path.join(DIST, "installateur")
ISCC = [os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Inno Setup 6", "ISCC.exe"),
        os.path.join(os.environ.get("ProgramFiles(x86)", ""), "Inno Setup 6", "ISCC.exe"),
        os.path.join(os.environ.get("ProgramFiles", ""), "Inno Setup 6", "ISCC.exe")]


def python_zip():
    os.makedirs(CACHE, exist_ok=True)
    path = os.path.join(CACHE, os.path.basename(PY_URL))
    if not os.path.isfile(path):
        print(f"Téléchargement de Python {PY_VERSION} embarqué (python.org)…")
        with urllib.request.urlopen(PY_URL, timeout=120) as r, open(path + ".tmp", "wb") as f:
            shutil.copyfileobj(r, f)
        os.replace(path + ".tmp", path)
    with open(path, "rb") as f:
        digest = hashlib.sha256(f.read()).hexdigest()
    if digest != PY_SHA256:
        os.remove(path)
        sys.exit(f"Empreinte inattendue pour {os.path.basename(path)} : fichier supprimé, rien n'est fabriqué.")
    return path


def stage():
    """Prépare dist/installateur/ : python/, app/, LISEZMOI.md (sans data/, sans __pycache__)."""
    bad = paquet.secrets_to_check()
    shutil.rmtree(STAGE, ignore_errors=True)
    with zipfile.ZipFile(python_zip()) as z:
        z.extractall(os.path.join(STAGE, "python"))
    problems = []
    for full, rel in paquet.files():
        if rel == "Lancer.bat":         # inutile : Python est fourni
            continue
        with open(full, "rb") as f:
            content = f.read()
        problems += [f"{rel} contient une info personnelle (« {s[:2]}… »)" for s in bad if s.encode("utf-8") in content]
        dst = os.path.join(STAGE, rel)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        with open(dst, "wb") as f:
            f.write(content)
    if problems:
        sys.exit("Installateur NON fabriqué :\n  - " + "\n  - ".join(problems))
    # Vérification : le programme démarre « à blanc » avec le Python embarqué
    r = subprocess.run([os.path.join(STAGE, "python", "python.exe"), os.path.join(STAGE, "app", "server.py"), "--verifier"],
                       cwd=STAGE, capture_output=True, text=True, timeout=60)
    if r.returncode:
        sys.exit("Le programme ne démarre pas avec le Python embarqué :\n" + (r.stdout + r.stderr)[-2000:])
    shutil.rmtree(os.path.join(STAGE, "data"), ignore_errors=True)   # créé par --verifier
    for base, dirs, _ in os.walk(STAGE):
        for d in dirs:
            if d == "__pycache__":
                shutil.rmtree(os.path.join(base, d), ignore_errors=True)


def iss(beta):
    num = paquet.number() or "0"
    with open(os.path.join(ROOT, "app", "version.txt"), encoding="utf-8") as f:
        tech = f.read().strip()
    name = "Stream Deck mobile" + (" (bêta)" if beta else "")
    folder = "StreamDeck-mobile" + ("-beta" if beta else "")
    out = f"StreamDeck-mobile-Setup-V{num}" + ("-beta" if beta else "")
    app_id = "{{8F3C6B2A-5D41-4E7A-9B0C-2E6D1F4A7C93}" if beta else "{{4B9E2C71-0A6F-4D38-8E15-7C2B9F3D6A40}"
    return f'''; Fichier généré par dev/installateur.py, ne pas modifier à la main
[Setup]
AppId={app_id}
AppName={name}
AppVersion={num}
AppVerName={name} V{num}
VersionInfoVersion={num}.0.0
VersionInfoDescription=Installation de {name}
VersionInfoProductName={name}
VersionInfoTextVersion=V{num} ({tech})
AppPublisher=Stream Deck mobile
DefaultDirName={{localappdata}}\\Programs\\{folder}
DefaultGroupName={name}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
OutputDir={DIST}
OutputBaseFilename={out}
SetupIconFile={os.path.join(ROOT, "app", "icone.ico")}
UninstallDisplayIcon={{app}}\\app\\icone.ico
UninstallDisplayName={name}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
RestartApplications=no
SetupLogging=yes

[Languages]
Name: "fr"; MessagesFile: "compiler:Languages\\French.isl"

[Tasks]
Name: "bureau"; Description: "Créer un raccourci sur le Bureau"; GroupDescription: "Raccourcis :"

[Files]
Source: "{STAGE}\\*"; DestDir: "{{app}}"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
Name: "{{userprograms}}\\{name}"; Filename: "{{app}}\\python\\pythonw.exe"; Parameters: """{{app}}\\app\\server.py"""; WorkingDir: "{{app}}"; IconFilename: "{{app}}\\app\\icone.ico"; Comment: "Lance le Stream Deck mobile (icône en bas à droite)"
Name: "{{userdesktop}}\\{name}"; Filename: "{{app}}\\python\\pythonw.exe"; Parameters: """{{app}}\\app\\server.py"""; WorkingDir: "{{app}}"; IconFilename: "{{app}}\\app\\icone.ico"; Comment: "Lance le Stream Deck mobile (icône en bas à droite)"; Tasks: bureau

[Run]
Filename: "{{app}}\\python\\pythonw.exe"; Parameters: """{{app}}\\app\\server.py"""; WorkingDir: "{{app}}"; Description: "Lancer {name} maintenant"; Flags: postinstall nowait skipifsilent

[UninstallDelete]
Type: filesandordirs; Name: "{{app}}\\app\\__pycache__"
Type: filesandordirs; Name: "{{app}}\\app\\outils\\__pycache__"
'''


def main():
    beta = "--beta" in sys.argv
    iscc = next((p for p in ISCC if os.path.isfile(p)), None)
    if not iscc:
        sys.exit("Inno Setup 6 introuvable : winget install --id JRSoftware.InnoSetup --exact --source winget")
    stage()
    script = os.path.join(DIST, "installateur.iss")
    with open(script, "w", encoding="utf-8-sig") as f:
        f.write(iss(beta))
    r = subprocess.run([iscc, "/Q", script])
    if r.returncode:
        sys.exit("Inno Setup a échoué.")
    exe = [n for n in os.listdir(DIST) if n.startswith("StreamDeck-mobile-Setup-V") and n.endswith(".exe")]
    exe.sort(key=lambda n: os.path.getmtime(os.path.join(DIST, n)))
    path = os.path.join(DIST, exe[-1])
    with open(path, "rb") as f:
        digest = hashlib.sha256(f.read()).hexdigest()
    print(f"Installateur créé : {path} ({os.path.getsize(path) / 1e6:.1f} Mo)\n  sha256 : {digest}")


if __name__ == "__main__":
    main()
