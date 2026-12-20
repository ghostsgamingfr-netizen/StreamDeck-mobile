"""Envoie l'annonce d'une version dans le salon Discord des bêta-testeurs (webhook).

Utilisation :  python dev/annonce_discord.py 1.9.5          (montre ce qui serait envoyé)
               python dev/annonce_discord.py 1.9.5 --oui    (envoie)
Fichiers lus (hors du dépôt) : ../annonces/V<num>-discord.txt (≤ 2000 caractères), ../annonces/V<num>.png (facultatif),
../cles-codes/discord-webhook.txt (adresse SECRÈTE du webhook, jamais dans le dépôt).
Ne JAMAIS lancer --oui sans l'accord de l'utilisateur pour CETTE annonce.
"""
import json
import os
import sys
import urllib.request
import uuid

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PARENT = os.path.dirname(ROOT)


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if not args:
        sys.exit(__doc__)
    num = args[0].lstrip("vV")
    txt = os.path.join(PARENT, "annonces", f"V{num}-discord.txt")
    png = os.path.join(PARENT, "annonces", f"V{num}.png")
    with open(txt, encoding="utf-8") as f:
        msg = f.read().strip()
    if len(msg) > 2000:
        sys.exit(f"Message trop long pour Discord : {len(msg)} caractères (2000 max).")
    print(msg, f"\n\n({len(msg)} caractères, image : {'oui' if os.path.isfile(png) else 'non'})")
    if "--oui" not in sys.argv:
        print("Rien n'a été envoyé. Pour envoyer : même commande avec --oui")
        return
    with open(os.path.join(PARENT, "cles-codes", "discord-webhook.txt"), encoding="utf-8") as f:
        url = f.read().strip()
    b = uuid.uuid4().hex
    body = (f"--{b}\r\nContent-Disposition: form-data; name=\"payload_json\"\r\nContent-Type: application/json\r\n\r\n"
            + json.dumps({"content": msg})).encode("utf-8")
    if os.path.isfile(png):
        with open(png, "rb") as f:
            body += (f"\r\n--{b}\r\nContent-Disposition: form-data; name=\"files[0]\"; filename=\"V{num}.png\"\r\n"
                     "Content-Type: image/png\r\n\r\n").encode() + f.read()
    body += f"\r\n--{b}--\r\n".encode()
    req = urllib.request.Request(url + "?wait=true", body, {"Content-Type": f"multipart/form-data; boundary={b}",
                                                            "User-Agent": "StreamDeck-mobile-annonce"})
    with urllib.request.urlopen(req, timeout=60) as r:
        print("Envoyé sur Discord." if r.status in (200, 204) else f"Réponse inattendue : {r.status}")


if __name__ == "__main__":
    main()
