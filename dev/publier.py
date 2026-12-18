"""
Publie une nouvelle version sur GitHub (pour la personne qui développe le Stream Deck, pas dans le paquet distribué).

  python dev/publier.py "Ce qui change"          → prépare et montre ce qui SERAIT publié, n'envoie rien
  python dev/publier.py "Ce qui change" --numero 1.4   → change d'abord le numéro montré aux gens (app/numero.txt)
  python dev/publier.py "Ce qui change" --oui    → envoie le code et crée la version : les gens reçoivent la mise à jour

Il faut git et gh (GitHub CLI) installés et connectés (gh auth login), et REPO rempli dans app/maj.py.
"""
import glob
import json
import os
import re
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "app"))
sys.path.insert(0, os.path.join(ROOT, "app", "outils"))
import paquet  # noqa: E402  (en premier : il répare le SSL d'Anaconda avant urllib)
import maj  # noqa: E402

FORBIDDEN = re.compile(r"(^|/)(data|dist|sauvegardes|__pycache__)/|\.(log|pyc|tmp|zip|env)$|(^|/)CLAUDE\.md$", re.I)


def tool(name, *places):
    found = shutil.which(name) or next((p for p in map(os.path.expandvars, places) if os.path.isfile(p)), None)
    if not found:
        sys.exit(f"{name} n'est pas installé.")
    return found


GIT = tool("git", r"%ProgramFiles%\Git\cmd\git.exe", r"%LOCALAPPDATA%\Programs\Git\cmd\git.exe")
GH = tool("gh", r"%ProgramFiles%\GitHub CLI\gh.exe", r"%LOCALAPPDATA%\Programs\GitHub CLI\gh.exe")
os.environ["PATH"] = os.path.dirname(GIT) + os.pathsep + os.environ.get("PATH", "")  # gh a besoin de git


def run(*cmd, check=True):
    r = subprocess.run(cmd, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    out = r.stdout.decode("utf-8", "replace").strip()
    if check and r.returncode:
        sys.exit(f"Échec : {os.path.basename(cmd[0])} {' '.join(cmd[1:3])}\n{out}")
    return out


def check_staged():
    """Dernier contrôle avant l'envoi : aucun fichier personnel, aucun secret de data/ dans ce qui part."""
    files = [f for f in run(GIT, "-c", "core.quotepath=off", "ls-files").splitlines() if f]
    bad = [f"{f} ne doit pas être publié" for f in files if FORBIDDEN.search(f)]
    personal = paquet.secrets_to_check() + [os.environ.get("USERPROFILE") or "\0"]
    for f in files:
        content = subprocess.run([GIT, "show", ":" + f], cwd=ROOT, stdout=subprocess.PIPE).stdout.lower()
        bad += [f"{f} contient une info personnelle (« {s[:2]}… »)" for s in personal if s.lower().encode("utf-8") in content]
    if bad:
        sys.exit("RIEN n'a été publié :\n  - " + "\n  - ".join(bad))
    return files


def main():
    args = sys.argv[1:]
    new = ""
    if "--numero" in args:
        i = args.index("--numero")
        new = maj.number((args[i + 1:i + 2] or [""])[0].lstrip("vV"))
        if not new:
            sys.exit("numéro invalide (ex. --numero 1.4)")
        del args[i:i + 2]
    notes = " ".join(a for a in args if not a.startswith("--")).strip()
    if not notes:
        sys.exit(__doc__)
    if not re.match(r"^[A-Za-z0-9-]+/[A-Za-z0-9._-]+$", maj.REPO):
        sys.exit("REPO n'est pas rempli dans app/maj.py (ex. \"compte/depot\").")
    run(GH, "auth", "status")
    if not os.path.isdir(os.path.join(ROOT, ".git")):
        run(GIT, "init", "-b", "main")
        run(GIT, "remote", "add", "origin", f"https://github.com/{maj.REPO}.git")
    # Les commits sont publics : adresse « noreply » de GitHub, jamais la vraie adresse mail
    me = json.loads(run(GH, "api", "user"))
    run(GIT, "config", "user.name", me["login"])
    run(GIT, "config", "user.email", f"{me['id']}+{me['login']}@users.noreply.github.com")
    run(GIT, "config", "credential.https://github.com.helper", f'!"{GH.replace(os.sep, "/")}" auth git-credential')

    if new:
        with open(os.path.join(ROOT, "app", "numero.txt"), "w", encoding="utf-8", newline="") as f:
            f.write(new + "\n")
    num = maj.number()
    if not num:
        sys.exit("app/numero.txt doit contenir le numéro de version (ex. 1.4)")
    title = f"Stream Deck mobile V{num}"
    names = [r["name"] for r in json.loads(run(GH, "release", "list", "--repo", maj.REPO, "--limit", "100", "--json", "name", check=False) or "[]")]
    if title in names:
        sys.exit(f"La V{num} est déjà publiée : choisis un nouveau numéro avec --numero")
    # Nouveautés montrées dans la fenêtre d'accueil de cette version (incluses dans le zip)
    with open(os.path.join(ROOT, "app", "nouveautes.txt"), "w", encoding="utf-8", newline="\n") as f:
        f.write(notes.strip() + "\n")
    paquet.main()
    ver = maj.version()
    zips = sorted(glob.glob(os.path.join(ROOT, "dist", "*.zip")), key=os.path.getmtime)
    with open(zips[-1], "rb") as f:
        if maj.check_files(maj.read_zip(f.read())) != ver:
            sys.exit("le zip ne correspond pas à la version")
    tag = "v" + ver.replace("-", ".").replace(" ", "-").replace(":", "")
    run(GIT, "add", "-A")
    files = check_staged()
    print(f"\nDépôt   : https://github.com/{maj.REPO}\nVersion : V{num} ({tag})\nNotes   : {notes}\n{len(files)} fichiers publics. Changements :")
    print(run(GIT, "-c", "core.quotepath=off", "diff", "--cached", "--stat") or "  (aucun)")
    if "--oui" not in sys.argv:
        print("\nRien n'a été envoyé. Pour publier : même commande avec --oui")
        return
    run(GIT, "commit", "--allow-empty", "-m", f"V{num} : {notes}")
    if '"name"' not in run(GH, "repo", "view", maj.REPO, "--json", "name", check=False):
        run(GH, "repo", "create", maj.REPO, "--public", "--description",
            "Transforme ton téléphone en Stream Deck pour OBS Studio et Streamlabs (Windows)")
    run(GIT, "push", "-u", "origin", "main")
    print(run(GH, "release", "create", tag, zips[-1], "--repo", maj.REPO, "--target", "main",
              "--title", title, "--notes", notes))
    print("Publié : les Stream Deck installés proposeront cette version dans les 6 heures (ou au prochain démarrage).")


if __name__ == "__main__":
    main()
