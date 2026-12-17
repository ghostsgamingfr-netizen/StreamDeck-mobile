"""
Crée les codes d'activation du Stream Deck (pour la personne qui le distribue, pas dans le paquet).

  Double-clic sur ce fichier (ou python dev/codes.py) → questions : pour qui, combien de temps, quel PC.
  python dev/codes.py nouveau "Pseudo" --duree 1m        → 1, 3, 6 ou 12 mois : 1m 3m 6m 12m · ou 1a, 45j, permanent
  python dev/codes.py nouveau "Pseudo" --duree permanent --pc 3F2A-91C0   → réservé à ce PC (identifiant montré sur l'écran de blocage)
  python dev/codes.py liste                               → les codes déjà donnés
  python dev/codes.py verifier CODE                       → pour qui, jusqu'à quand
  python dev/codes.py init                                → crée la clé (une seule fois)

La clé SECRÈTE est rangée HORS du dépôt git, dans ../cles-codes/ (à côté du dossier StreamDeck-mobile).
⚠️ Garde-la précieusement (copie sur une clé USB) et ne la donne à personne :
   - perdue : tu ne pourras plus créer de codes (il faudrait une nouvelle clé, et tous les anciens codes seraient refusés) ;
   - volée : quelqu'un pourrait créer des codes à ta place.
"""
import calendar
import csv
import datetime
import os
import re
import secrets
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "app"))
import licence  # noqa: E402

KEYS = os.path.join(os.path.dirname(ROOT), "cles-codes")
SECRET = os.path.join(KEYS, "cle-secrete.txt")
BOOK = os.path.join(KEYS, "codes-donnes.csv")
HEAD = ["créé le", "pour", "numéro", "valable jusqu'au", "PC", "code"]


def load_secret():
    try:
        with open(SECRET, encoding="utf-8") as f:
            key = bytes.fromhex(re.sub(r"[^0-9a-fA-F]", "", f.read().split("clé :")[-1]))
    except OSError:
        sys.exit(f"Pas de clé : lance d'abord « python dev/codes.py init ».\n(Cherchée ici : {SECRET})")
    if len(key) != 32 or licence.public_key(key).hex() != licence.PUBLIC_KEY:
        sys.exit("Cette clé ne correspond pas à la clé publique d'app/licence.py : les codes seraient refusés.")
    return key


def init():
    if os.path.exists(SECRET):
        sys.exit(f"Une clé existe déjà ({SECRET}). La remplacer rendrait tous les codes déjà donnés invalides.")
    os.makedirs(KEYS, exist_ok=True)
    key = secrets.token_bytes(32)
    with open(SECRET, "w", encoding="utf-8") as f:
        f.write("Clé SECRÈTE des codes d'activation du Stream Deck. Ne la donne à personne, ne la publie pas, garde une copie.\n"
                f"clé : {key.hex()}\n")
    path = os.path.join(ROOT, "app", "licence.py")
    with open(path, encoding="utf-8") as f:
        src = f.read()
    src, n = re.subn(r'^PUBLIC_KEY = ".*?"', f'PUBLIC_KEY = "{licence.public_key(key).hex()}"', src, count=1, flags=re.M)
    if n != 1:
        sys.exit("PUBLIC_KEY introuvable dans app/licence.py")
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(src)
    print(f"Clé créée : {SECRET}\nClé publique écrite dans app/licence.py.\n⚠️ Fais une copie de sauvegarde du dossier {KEYS}.")


def until_of(text, today=None):
    """« 1m », « 3 mois », « 1a », « 45j », « permanent » → date de fin (None = permanent)."""
    t = str(text).strip().lower().replace(" ", "")
    if t in ("p", "perm", "permanent", "illimite", "illimité", "toujours"):
        return None
    m = re.match(r"^(\d{1,3})(m|mois|a|an|ans|j|jour|jours)$", t)
    if not m or int(m.group(1)) == 0:
        raise ValueError("durée inconnue : écris par exemple 1m, 3m, 6m, 1a, 30j ou permanent")
    n, unit, today = int(m.group(1)), m.group(2)[0], today or datetime.date.today()
    if unit == "j":
        return today + datetime.timedelta(days=n)
    months = n * 12 if unit == "a" else n
    y, mo = divmod(today.month - 1 + months, 12)
    y, mo = today.year + y, mo + 1
    return datetime.date(y, mo, min(today.day, calendar.monthrange(y, mo)[1]))


def given():
    try:
        with open(BOOK, encoding="utf-8-sig", newline="") as f:
            return list(csv.DictReader(f, delimiter=";"))
    except OSError:
        return []


def new(name, duration, pc=None):
    key = load_secret()
    name = str(name).strip()[:60]
    if not name:
        raise ValueError("indique pour qui est le code")
    if pc:
        pc = pc.strip().upper()
        if not re.match(r"^[0-9A-F]{4}-?[0-9A-F]{4}$", pc):
            raise ValueError("identifiant de PC invalide (8 caractères, ex. 3F2A-91C0)")
        pc = pc.replace("-", "")[:4] + "-" + pc.replace("-", "")[-4:]
    until = until_of(duration)
    used = {r.get("numéro") for r in given()}
    number = next(n for n in iter(lambda: secrets.randbelow(2 ** 32), None) if str(n) not in used)
    code = licence.make(key, number, until, pc)
    licence.read(code)  # contrôle : le Stream Deck l'acceptera
    fresh = not os.path.exists(BOOK)
    with open(BOOK, "a", encoding="utf-8-sig" if fresh else "utf-8", newline="") as f:
        w = csv.writer(f, delimiter=";")
        if fresh:
            w.writerow(HEAD)
        w.writerow([datetime.date.today().isoformat(), name, number, until.isoformat() if until else "permanent", pc or "tous", code])
    return code, until, number


def show(code, until, name, pc):
    print("\n" + "=" * 70)
    print(f"Code pour {name} — {'PERMANENT' if until is None else 'valable jusqu’au ' + until.strftime('%d/%m/%Y')}"
          f"{' — réservé au PC ' + pc if pc else ''}\n")
    print(code)
    print("=" * 70)
    print("À coller dans le Stream Deck (écran de blocage, ou ⚙️ › Code d'activation).")
    print(f"Noté dans {BOOK}")


def ask():
    print("Nouveau code d'activation du Stream Deck\n")
    name = input("Pour qui ? (pseudo) : ")
    print("Durée : 1m, 3m, 6m, 12m, 1a, 30j… ou permanent")
    duration = input("Combien de temps ? : ")
    pc = input("Réservé à un PC ? (son identifiant, ou Entrée pour tous) : ").strip() or None
    code, until, _ = new(name, duration, pc)
    show(code, until, name, pc)


def main(argv):
    try:
        if not argv:
            ask()
            input("\nEntrée pour fermer…")
        elif argv[0] == "init":
            init()
        elif argv[0] == "nouveau" and len(argv) >= 2:
            dur = argv[argv.index("--duree") + 1] if "--duree" in argv else sys.exit("il manque --duree (ex. --duree 1m)")
            pc = argv[argv.index("--pc") + 1] if "--pc" in argv else None
            code, until, _ = new(argv[1], dur, pc)
            show(code, until, argv[1], pc)
        elif argv[0] == "liste":
            rows = given()
            for r in rows:
                print(f"{r['créé le']}  {r['pour'][:24]:24}  jusqu'au {r['valable jusqu' + chr(39) + 'au']:10}  PC {r['PC']}")
            print(f"{len(rows)} code(s)")
        elif argv[0] == "verifier" and len(argv) >= 2:
            info = licence.read(" ".join(argv[1:]))
            who = next((r["pour"] for r in given() if r["numéro"] == str(info["number"])), "inconnu (pas dans ta liste)")
            end = info["until"]
            print(f"Code valide, pour : {who}\nJusqu'au : {'permanent' if end is None else end.strftime('%d/%m/%Y')}"
                  f"{' (EXPIRÉ)' if end and end < datetime.date.today() else ''}\nPC : {info['pc'] or 'tous'}")
        else:
            print(__doc__)
    except (ValueError, licence.CodeError) as e:
        sys.exit(f"Erreur : {e}")


if __name__ == "__main__":
    if sys.stdout and hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    main(sys.argv[1:])
