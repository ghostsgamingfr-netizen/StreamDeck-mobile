"""
Compte Twitch du Stream Deck : connexion, envoi de messages dans le chat et actions de streameur/modérateur.

- Connexion par « code d'appareil » (Device Code Flow) : le serveur demande un code à Twitch, la personne
  le valide sur twitch.tv/activate (depuis n'importe quel appareil). Aucun mot de passe ne passe par ici.
- Le jeton est rangé dans data/twitch.json et n'est JAMAIS envoyé au navigateur : le téléphone demande une
  action (envoyer un message, bannir…) et c'est le serveur qui appelle l'API Helix de Twitch.
- Bibliothèque standard uniquement (urllib).
"""
import calendar
import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

# Client ID de l'application Twitch (type « Public ») utilisée pour la connexion.
# Pour distribuer le programme, crée l'application une fois sur https://dev.twitch.tv/console/apps et colle
# son Client ID ici : les autres n'auront rien à configurer. Il peut aussi être réglé dans ⚙️ (twitch_client_id).
# Un Client ID n'est pas un secret (il n'y a pas de « Client Secret » avec ce type de connexion).
DEFAULT_CLIENT_ID = ""

SCOPES = [
    "user:write:chat",                   # écrire dans le chat
    "moderator:manage:banned_users",     # ban / timeout / unban
    "moderator:manage:chat_messages",    # supprimer un message / vider le chat
    "moderator:manage:chat_settings",    # mode lent, abonnés, émotes, followers
    "moderator:manage:announcements",    # annonces
    "moderator:manage:shoutouts",        # shoutout
    "channel:manage:raids",              # lancer / annuler un raid
    "channel:manage:broadcast",          # marqueurs
    "channel:edit:commercial",           # lancer une pub
    "clips:edit",                        # créer un clip
    "channel:manage:polls",              # sondages
    "channel:manage:predictions",        # prédictions
    "channel:read:redemptions",          # réactions aux points de chaîne (EventSub)
    "moderator:read:followers",          # réactions aux follows (EventSub)
]

# Adresses de Twitch (remplaçables pour les tests avec un faux serveur)
ID_URL = os.environ.get("STREAMDECK_TWITCH_ID", "https://id.twitch.tv/oauth2")
API_URL = os.environ.get("STREAMDECK_TWITCH_API", "https://api.twitch.tv/helix")
LOGIN_RE = re.compile(r"^[a-z0-9_]{2,25}$")
ANNOUNCE_COLORS = ("primary", "blue", "green", "orange", "purple")


class TwitchError(Exception):
    pass


def _login(v, what="chaîne"):
    v = str(v or "").strip().lstrip("#@").lower()
    if not LOGIN_RE.match(v):
        raise TwitchError(f"nom de {what} Twitch invalide")
    return v


def _text(v, limit, what="message"):
    v = str(v or "").strip()
    if not v:
        raise TwitchError(f"{what} vide")
    return v[:limit]


POLL_ACTIONS = ("poll_get", "poll_create", "poll_end", "prediction_get", "prediction_create", "prediction_lock",
                "prediction_resolve", "prediction_cancel")


def _id(v):
    v = str(v or "")
    if not re.match(r"^[A-Za-z0-9_-]{1,80}$", v):
        raise TwitchError("identifiant invalide")
    return v


def _poll_view(d):
    """Sondage pour l'interface (titre, choix et votes, temps restant)."""
    if not isinstance(d, dict) or not d.get("id"):
        return None
    left = None
    if d.get("status") == "ACTIVE":
        try:
            start = calendar.timegm(time.strptime(str(d.get("started_at"))[:19], "%Y-%m-%dT%H:%M:%S"))
            left = max(0, int(start + int(d.get("duration") or 0) - time.time()))
        except (ValueError, OverflowError):
            left = None
    return {"id": str(d["id"]), "title": str(d.get("title") or "")[:60], "status": str(d.get("status") or ""), "left": left,
            "choices": [{"id": str(c.get("id")), "title": str(c.get("title") or "")[:25], "votes": int(c.get("votes") or 0)}
                        for c in d.get("choices") or [] if isinstance(c, dict)]}


def _pred_view(d):
    if not isinstance(d, dict) or not d.get("id"):
        return None
    left = None
    if d.get("status") == "ACTIVE":
        try:
            start = calendar.timegm(time.strptime(str(d.get("created_at"))[:19], "%Y-%m-%dT%H:%M:%S"))
            left = max(0, int(start + int(d.get("prediction_window") or 0) - time.time()))
        except (ValueError, OverflowError):
            left = None
    return {"id": str(d["id"]), "title": str(d.get("title") or "")[:45], "status": str(d.get("status") or ""), "left": left,
            "winner": d.get("winning_outcome_id"),
            "outcomes": [{"id": str(o.get("id")), "title": str(o.get("title") or "")[:25], "users": int(o.get("users") or 0),
                          "points": int(o.get("channel_points") or 0), "color": "blue" if o.get("color") == "BLUE" else "pink"}
                         for o in d.get("outcomes") or [] if isinstance(o, dict)]}


class Twitch:
    def __init__(self, path, client_id_fn=None):
        self.path = path
        self.client_id_fn = client_id_fn or (lambda: "")
        self.lock = threading.Lock()
        self.pending = None   # connexion en cours : {user_code, uri, expires, error}
        self.ids = {}         # pseudo -> id Twitch
        self.games = {}       # pseudo -> (catégorie, heure) pour {jeu}
        self.names = {}       # pseudo -> nom affiché (majuscules) pour {cible}
        self.emote_cache = {}  # liste d'émotes Twitch (sélecteur du chat)
        self.data = self._load()
        self.live = {"t": 0, "busy": False, "info": None}  # cache du nombre de viewers

    # ---- Viewers et heure de début du live (GET /streams, aucun droit spécial nécessaire) ----
    def live_info(self, channel_fn=None):
        """Renvoie tout de suite la dernière valeur connue ({channel, viewers, started} ou None si hors ligne)
        et la rafraîchit en arrière-plan toutes les 30 s (Twitch ne met les viewers à jour qu'environ chaque minute).
        channel_fn() donne la chaîne qui est en live (celle du chat) : le compte connecté peut être un autre
        compte (modérateur). Sans chaîne, on prend le compte connecté."""
        d, c = self.data, self.live
        if not d:
            c["info"] = None
            return None
        if not c["busy"] and time.time() - c["t"] > 30:
            c["busy"], c["t"] = True, time.time()
            try:
                ch = _login(channel_fn() if channel_fn else "")
            except Exception:  # chaîne absente ou invalide
                ch = d.get("login")
            threading.Thread(target=self._fetch_live, args=(ch,), daemon=True).start()
        return c["info"]

    def _fetch_live(self, channel):
        try:
            data = self._helix("GET", "/streams", {"user_login": channel}).get("data") or []
            s = data[0] if data else None
            self.live["info"] = {"channel": channel, "viewers": int(s.get("viewer_count") or 0),
                                 "started": s.get("started_at")} if s else None
        except (TwitchError, ValueError, TypeError, AttributeError):
            pass  # on garde l'ancienne valeur ; nouvel essai dans 30 s
        finally:
            self.live["busy"] = False

    # ---- Stockage du jeton (data/twitch.json) ----
    def _load(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                d = json.load(f)
            return d if isinstance(d, dict) and d.get("access_token") else None
        except (OSError, ValueError):
            return None

    def _save(self, d):
        self.data = d
        if d is None:
            try:
                os.remove(self.path)
            except OSError:
                pass
            return
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f, indent=2)
        os.replace(tmp, self.path)

    def client_id(self):
        return str(self.client_id_fn() or DEFAULT_CLIENT_ID or "").strip()

    # ---- Ce que le navigateur a le droit de savoir (jamais le jeton) ----
    def status(self):
        d, p = self.data, self.pending
        out = {"configured": bool(self.client_id()), "defaultClientId": bool(DEFAULT_CLIENT_ID),
               "logged": bool(d), "login": d.get("login") if d else None, "name": d.get("name") if d else None}
        if d:
            out["missing"] = [s for s in SCOPES if s not in (d.get("scopes") or [])]
        if p:
            out["pending"] = {"code": p["user_code"], "uri": p["uri"], "left": max(0, int(p["expires"] - time.time())),
                              "error": p.get("error")}
        return out

    # ---- HTTP ----
    def _http(self, method, url, params=None, body=None, form=None, token=None):
        if params:
            url += "?" + urllib.parse.urlencode(params)
        headers, data = {"Accept": "application/json"}, None
        if form is not None:
            data = urllib.parse.urlencode(form).encode()
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        elif body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        if token:
            headers["Authorization"] = "Bearer " + token
            headers["Client-Id"] = (self.data or {}).get("client_id") or self.client_id()
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                raw = r.read()
                return r.status, (json.loads(raw) if raw else {})
        except urllib.error.HTTPError as e:
            raw = e.read()
            try:
                return e.code, json.loads(raw) if raw else {}
            except ValueError:
                return e.code, {"message": raw.decode("utf-8", "replace")[:200]}
        except (urllib.error.URLError, OSError) as e:
            reason = getattr(e, "reason", e)
            if "unknown url type" in str(reason):
                raise TwitchError("ton Python n'a pas le module SSL (https) : réinstalle Python depuis python.org "
                                  "(coche « Add Python to PATH »), puis relance le Stream Deck.")
            raise TwitchError(f"Twitch injoignable ({reason}). Vérifie la connexion Internet du PC.")

    # ---- Connexion par code (Device Code Flow) ----
    def start_login(self):
        cid = self.client_id()
        if not cid:
            raise TwitchError("aucun Client ID Twitch configuré (voir ⚙️ › Compte Twitch)")
        st, d = self._http("POST", ID_URL + "/device", form={"client_id": cid, "scopes": " ".join(SCOPES)})
        if st != 200 or "device_code" not in d:
            msg = d.get("message") or f"erreur {st}"
            if "invalid client" in msg.lower():
                msg = "Client ID refusé par Twitch (vérifie-le, et que l'appli est de type « Public »)"
            raise TwitchError("connexion Twitch impossible : " + msg)
        pend = {"user_code": d["user_code"], "uri": d.get("verification_uri", "https://www.twitch.tv/activate"),
                "expires": time.time() + int(d.get("expires_in", 1800)), "device": d["device_code"],
                "interval": max(1, int(d.get("interval", 5))), "cid": cid}
        self.pending = pend
        threading.Thread(target=self._poll, args=(pend,), daemon=True).start()
        return self.status()

    def cancel_login(self):
        self.pending = None

    def _poll(self, pend):
        form = {"client_id": pend["cid"], "scopes": " ".join(SCOPES), "device_code": pend["device"],
                "grant_type": "urn:ietf:params:oauth:grant-type:device_code"}
        while self.pending is pend and time.time() < pend["expires"]:
            time.sleep(pend["interval"])
            if self.pending is not pend:
                return
            try:
                st, d = self._http("POST", ID_URL + "/token", form=form)
            except TwitchError:
                continue  # coupure réseau passagère : on réessaie
            if st == 200 and d.get("access_token"):
                try:
                    self._finish_login(d, pend["cid"])
                except TwitchError as e:
                    pend["error"] = str(e)
                return
            msg = str(d.get("message", ""))
            if msg == "authorization_pending":
                continue
            if msg == "slow_down":
                pend["interval"] += 5
                continue
            pend["error"] = "connexion refusée ou expirée, recommence" if msg in ("access_denied", "invalid device code") else (msg or f"erreur {st}")
            return
        if self.pending is pend:
            pend["error"] = "le code a expiré, recommence"

    def _finish_login(self, tok, cid):
        req =urllib.request.Request(ID_URL + "/validate", headers={"Authorization": "OAuth " + tok["access_token"]})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                v = json.loads(r.read())
        except (urllib.error.URLError, OSError, ValueError) as e:
            raise TwitchError(f"vérification du compte impossible : {e}")
        name = v.get("login")
        try:  # nom d'affichage (majuscules, accents)
            st, d = self._http("GET", API_URL + "/users", {"id": v.get("user_id")}, token=tok["access_token"])
            name = d["data"][0].get("display_name") or name
        except (TwitchError, KeyError, IndexError, TypeError):
            pass
        with self.lock:
            self._save({"client_id": cid, "access_token": tok["access_token"], "refresh_token": tok.get("refresh_token", ""),
                        "scopes": v.get("scopes") or tok.get("scope") or [], "login": v.get("login"),
                        "user_id": v.get("user_id"), "name": name, "since": int(time.time())})
            self.pending = None

    def logout(self):
        d = self.data
        self.pending = None
        with self.lock:
            self._save(None)
        if d:
            try:
                self._http("POST", ID_URL + "/revoke", form={"client_id": d.get("client_id", ""), "token": d["access_token"]})
            except TwitchError:
                pass

    def _refresh(self):
        d = self.data
        if not d or not d.get("refresh_token"):
            return False
        st, r = self._http("POST", ID_URL + "/token", form={"client_id": d.get("client_id", ""), "grant_type": "refresh_token",
                                                          "refresh_token": d["refresh_token"]})
        if st != 200 or not r.get("access_token"):
            return False
        with self.lock:
            self._save({**d, "access_token": r["access_token"], "refresh_token": r.get("refresh_token", d["refresh_token"])})
        return True

    # ---- API Helix ----
    def _helix(self, method, path, params=None, body=None):
        if not self.data:
            raise TwitchError("connecte d'abord ton compte Twitch (⚙️ › Compte Twitch)")
        for attempt in (0, 1):
            st, d = self._http(method, API_URL + path, params=params, body=body, token=self.data["access_token"])
            scope_err = "scope" in str(d.get("message", "")).lower()
            if st == 401 and not scope_err and attempt == 0 and self._refresh():
                continue
            break
        if st == 401 and not scope_err:
            with self.lock:
                self._save(None)
            raise TwitchError("la connexion Twitch a expiré : reconnecte ton compte dans ⚙️")
        if st >= 400:
            msg = str(d.get("message") or d.get("error") or f"erreur {st}")
            low = msg.lower()
            if "scope" in low:
                msg = "autorisation manquante : déconnecte puis reconnecte ton compte Twitch"
            elif st == 403 or ("moderator" in low and "not" in low):
                msg = "ton compte n'a pas le droit de faire ça sur cette chaîne (il faut être le streameur ou modérateur)"
            elif st == 429:
                msg = "trop de demandes, attends quelques secondes"
            raise TwitchError("Twitch : " + msg)
        return d

    def user_id(self, login, what="chaîne"):
        login = _login(login, what)
        if login in self.ids:
            return self.ids[login]
        data = self._helix("GET", "/users", {"login": login}).get("data") or []
        if not data:
            raise TwitchError(f"{what} Twitch « {login} » introuvable")
        self.ids[login] = data[0]["id"]
        self.names[login] = str(data[0].get("display_name") or login)[:40]
        return data[0]["id"]

    def display(self, login):
        """Nom officiel de la chaîne (avec ses majuscules), ou le pseudo tel quel si Twitch ne répond pas."""
        try:
            low = _login(login)
            self.user_id(low)
            name = self.names.get(low) or ""
            return name if name.lower() == low else login  # nom en caractères non latins : on garde le pseudo (liens)
        except Exception:  # noqa: BLE001
            return login

    def game(self, login):
        """Catégorie de la chaîne (celle du live en cours ou du dernier live), "" si inconnue. Cache 10 min."""
        try:
            login = _login(login)
        except TwitchError:
            return ""
        hit = self.games.get(login)
        if hit and time.monotonic() - hit[1] < 600:
            return hit[0]
        try:
            data = self._helix("GET", "/channels", {"broadcaster_id": self.user_id(login)}).get("data") or []
            name = str((data[0] if data else {}).get("game_name") or "")[:80]
        except Exception as e:  # noqa: BLE001 : le message part quand même, sans le jeu
            print(f"[twitch] catégorie de {login} : {e}")
            return ""
        self.games[login] = (name, time.monotonic())
        return name

    def _target(self, req):
        uid = str(req.get("user_id") or "")
        if uid.isdigit():
            return uid
        return self.user_id(req.get("user"), "utilisateur")

    def _emotes(self, path, bid):
        """Liste d'émotes Twitch [{id, name, set}], gardée 30 min en mémoire."""
        key = path + ":" + (bid or "")
        hit = self.emote_cache.get(key)
        if hit and time.time() - hit[0] < 1800:
            return hit[1]
        d = self._helix("GET", path, {"broadcaster_id": bid} if bid else None)
        out = []
        for e in d.get("data") or []:
            if isinstance(e, dict) and str(e.get("id", "")).replace("_", "").isalnum() \
                    and isinstance(e.get("name"), str) and e["name"] and not any(c.isspace() for c in e["name"]):
                kind = "global" if not bid else {"subscriptions": "sub", "follower": "follow"}.get(e.get("emote_type"), "chaine")
                out.append({"id": str(e["id"]), "name": str(e["name"])[:60], "set": kind})
        self.emote_cache[key] = (time.time(), out)
        return out

    def _polls(self, act, req, me):
        """Sondages (poll_*) et prédictions (prediction_*) de sa propre chaîne."""
        try:
            if act == "poll_get":
                d = (self._helix("GET", "/polls", {"broadcaster_id": me, "first": 1}).get("data") or [None])[0]
                return {"ok": True, "poll": _poll_view(d)}
            if act == "poll_create":
                title = _text(req.get("title"), 60, "question")
                choices = [str(c).strip()[:25] for c in (req.get("choices") or []) if str(c).strip()][:5]
                if len(choices) < 2:
                    raise TwitchError("il faut au moins 2 choix")
                dur = int(req.get("duration") or 120)
                if not 15 <= dur <= 1800:
                    raise TwitchError("durée du sondage invalide (15 s à 30 min)")
                d = self._helix("POST", "/polls", body={"broadcaster_id": me, "title": title, "duration": dur,
                                                        "choices": [{"title": c} for c in choices]})
                return {"ok": True, "info": "Sondage lancé", "poll": _poll_view((d.get("data") or [None])[0])}
            if act == "poll_end":
                pid = _id(req.get("id"))
                status = "ARCHIVED" if req.get("hide") else "TERMINATED"
                d = self._helix("PATCH", "/polls", body={"broadcaster_id": me, "id": pid, "status": status})
                return {"ok": True, "info": "Sondage terminé", "poll": _poll_view((d.get("data") or [None])[0])}
            if act == "prediction_get":
                d = (self._helix("GET", "/predictions", {"broadcaster_id": me, "first": 1}).get("data") or [None])[0]
                return {"ok": True, "prediction": _pred_view(d)}
            if act == "prediction_create":
                title = _text(req.get("title"), 45, "question")
                outs = [str(c).strip()[:25] for c in (req.get("outcomes") or []) if str(c).strip()][:10]
                if len(outs) < 2:
                    raise TwitchError("il faut au moins 2 réponses")
                win = int(req.get("window") or 120)
                if not 30 <= win <= 1800:
                    raise TwitchError("durée des votes invalide (30 s à 30 min)")
                d = self._helix("POST", "/predictions", body={"broadcaster_id": me, "title": title, "prediction_window": win,
                                                              "outcomes": [{"title": c} for c in outs]})
                return {"ok": True, "info": "Prédiction lancée", "prediction": _pred_view((d.get("data") or [None])[0])}
            body = {"broadcaster_id": me, "id": _id(req.get("id"))}
            if act == "prediction_lock":
                body["status"], info = "LOCKED", "Votes fermés"
            elif act == "prediction_cancel":
                body["status"], info = "CANCELED", "Prédiction annulée (points rendus)"
            else:  # prediction_resolve
                body["status"], body["winning_outcome_id"], info = "RESOLVED", _id(req.get("outcome")), "Résultat validé"
            d = self._helix("PATCH", "/predictions", body=body)
            return {"ok": True, "info": info, "prediction": _pred_view((d.get("data") or [None])[0])}
        except TwitchError as e:
            low = str(e).lower()
            if "affiliate" in low or "partner" in low or "pas le droit" in low:
                raise TwitchError("sondages et prédictions : réservés aux chaînes Affiliées ou Partenaires, avec le compte "
                                  "du streameur connecté (pas un compte modérateur)")
            if "active" in low and ("already" in low or "exist" in low):
                raise TwitchError("il y a déjà un sondage ou une prédiction en cours")
            raise

    def do(self, req):
        """Exécute une action demandée par l'interface. Liste fermée : rien d'autre n'est possible."""
        if not isinstance(req, dict):
            raise TwitchError("requête invalide")
        act = req.get("action")
        if not self.data:
            raise TwitchError("connecte d'abord ton compte Twitch (⚙️ › Compte Twitch)")
        me = self.data["user_id"]
        if act in ("raid", "unraid", "marker", "commercial"):  # actions de streameur : toujours sur sa propre chaîne
            if act == "raid":
                to = self.user_id(req.get("user"))
                if to == me:
                    raise TwitchError("impossible de se raid soi-même")
                d = self._helix("POST", "/raids", {"from_broadcaster_id": me, "to_broadcaster_id": to})
                return {"ok": True, "info": f"Raid vers {req.get('user')} lancé (il part dans ~90 s, ou tout de suite depuis Twitch)"}
            if act == "unraid":
                self._helix("DELETE", "/raids", {"broadcaster_id": me})
                return {"ok": True, "info": "Raid annulé"}
            if act == "marker":
                desc = str(req.get("description") or "")[:140]
                self._helix("POST", "/streams/markers", body={"user_id": me, **({"description": desc} if desc else {})})
                return {"ok": True, "info": "Marqueur ajouté"}
            length = int(req.get("length") or 30)
            if length not in (30, 60, 90, 120, 150, 180):
                raise TwitchError("durée de pub invalide")
            d = self._helix("POST", "/channels/commercial", body={"broadcaster_id": me, "length": length})
            return {"ok": True, "info": f"Pub de {length} s lancée"}

        if act in POLL_ACTIONS:  # sondages et prédictions : seulement sur sa propre chaîne (compte du streameur)
            return self._polls(act, req, me)

        if act == "rewards":  # lecture seule : noms des récompenses de points de chaîne (éditeur des réactions)
            d = self._helix("GET", "/channel_points/custom_rewards", {"broadcaster_id": me})
            return {"ok": True, "rewards": sorted({str(r.get("title") or "")[:60] for r in d.get("data") or []
                                                   if isinstance(r, dict) and r.get("title")})}

        if act == "emotes":  # lecture seule : émotes Twitch globales + celles de la chaîne (pour le sélecteur)
            out = self._emotes("/chat/emotes/global", None)
            try:
                out = self._emotes("/chat/emotes", self.user_id(req.get("channel"))) + out
            except TwitchError:
                pass  # chaîne inconnue : on garde au moins les émotes globales
            return {"ok": True, "emotes": out}

        bid = self.user_id(req.get("channel"))
        mod = {"broadcaster_id": bid, "moderator_id": me}
        if act == "say":
            body = {"broadcaster_id": bid, "sender_id": me, "message": _text(req.get("message"), 500)}
            if req.get("reply"):
                body["reply_parent_message_id"] = str(req["reply"])[:64]
            d = self._helix("POST", "/chat/messages", body=body)
            r = (d.get("data") or [{}])[0]
            if r.get("is_sent") is False:
                raise TwitchError("message refusé : " + str((r.get("drop_reason") or {}).get("message") or "raison inconnue"))
            return {"ok": True}
        if act == "delete":
            self._helix("DELETE", "/moderation/chat", {**mod, "message_id": str(req.get("message_id") or "")[:64]})
            return {"ok": True, "info": "Message supprimé"}
        if act == "clear":
            self._helix("DELETE", "/moderation/chat", mod)
            return {"ok": True, "info": "Chat vidé"}
        if act in ("ban", "timeout"):
            data = {"user_id": self._target(req)}
            if act == "timeout":
                dur = int(req.get("duration") or 600)
                if not 1 <= dur <= 1209600:
                    raise TwitchError("durée invalide (1 s à 14 jours)")
                data["duration"] = dur
            if req.get("reason"):
                data["reason"] = str(req["reason"])[:500]
            self._helix("POST", "/moderation/bans", mod, body={"data": data})
            return {"ok": True, "info": "Utilisateur banni" if act == "ban" else "Timeout appliqué"}
        if act == "unban":
            self._helix("DELETE", "/moderation/bans", {**mod, "user_id": self._target(req)})
            return {"ok": True, "info": "Utilisateur débanni"}
        if act == "settings":
            allowed = {"slow_mode": bool, "slow_mode_wait_time": int, "follower_mode": bool, "follower_mode_duration": int,
                       "subscriber_mode": bool, "emote_mode": bool, "unique_chat_mode": bool}
            body = {k: t(req[k]) for k, t in allowed.items() if k in req and req[k] is not None}
            if not body:
                raise TwitchError("aucun réglage demandé")
            d = self._helix("PATCH", "/chat/settings", mod, body=body)
            return {"ok": True, "settings": (d.get("data") or [{}])[0]}
        if act == "get_settings":
            d = self._helix("GET", "/chat/settings", mod)
            return {"ok": True, "settings": (d.get("data") or [{}])[0], "own": bid == me}
        if act == "announce":
            color = req.get("color") if req.get("color") in ANNOUNCE_COLORS else "primary"
            self._helix("POST", "/chat/announcements", mod, body={"message": _text(req.get("message"), 500), "color": color})
            return {"ok": True}
        if act == "clip":
            try:
                d = self._helix("POST", "/clips", {"broadcaster_id": bid})
            except TwitchError as e:
                low = str(e).lower()
                if "not live" in low or "offline" in low or "404" in low or "not found" in low:
                    raise TwitchError("impossible de créer un clip : la chaîne n'est pas en live")
                if "clip" in low and ("disabled" in low or "restricted" in low):
                    raise TwitchError("les clips sont désactivés sur cette chaîne")
                raise
            cid = str((d.get("data") or [{}])[0].get("id") or "")
            if not re.match(r"^[A-Za-z0-9_-]{1,120}$", cid):
                raise TwitchError("Twitch n'a pas renvoyé de clip")
            return {"ok": True, "info": "Clip créé (il sera visible dans quelques secondes)", "url": "https://clips.twitch.tv/" + cid}
        if act == "shoutout":
            to = self._target(req)
            self._helix("POST", "/chat/shoutouts", {"from_broadcaster_id": bid, "to_broadcaster_id": to, "moderator_id": me})
            return {"ok": True, "info": "Shoutout envoyé"}
        raise TwitchError("action Twitch inconnue")
