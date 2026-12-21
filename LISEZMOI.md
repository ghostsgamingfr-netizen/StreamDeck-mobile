# 🎛️ Stream Deck mobile

Ton téléphone devient une télécommande pour ton PC : lancer des logiciels, piloter ton stream (live, enregistrement, scènes, micro, clips), raccourcis clavier, contrôle média…

Ça marche avec **Streamlabs Desktop** et **OBS Studio**. Il n'y a rien à installer sur le téléphone : c'est une page web servie par ton PC sur ton Wi-Fi.

## 1. Installation (5 minutes)

1. Double-clique sur **`Lancer.bat`**. Il faut **Python 3.8+** (gratuit, python.org) ; tu n'as besoin d'aucun module en plus.
   **Si Python n'est pas installé**, Lancer.bat le détecte : il ouvre un **guide illustré** dans le navigateur
   (`app/aide/installer-python.html`) et propose de **l'installer tout de suite** avec winget, l'installeur intégré à
   Windows (réponds **O**). Sinon, il ouvre python.org pour une installation à la main (coche « Add python.exe to PATH »).
   Il trouve aussi un Python déjà installé hors du PATH (dossiers habituels, Anaconda, Miniconda).
2. Si Windows demande l'autorisation pour le pare-feu, coche **Réseaux privés** et accepte.
   Pour avoir un raccourci **Stream Deck mobile** (avec son icône) sur le Bureau et dans le menu Démarrer : bouton
   **🖥️ Créer le raccourci sur le Bureau** à la fin de l'assistant ou dans ⚙️, ou clic droit sur l'icône en bas à droite.
   (Le raccourci est créé directement par le programme, sans fichier .bat : pas d'alerte d'antivirus.)
   Si tu déplaces le dossier du programme, recrée le raccourci de la même façon.
3. L'interface s'ouvre dans le navigateur du PC et, au premier lancement, l'**assistant de configuration** démarre :
   - tu choisis ton logiciel (OBS ou Streamlabs) et s'il tourne sur ce PC ou sur un autre ;
   - un **tuto en images** montre où cliquer dans OBS (*Outils → Paramètres du serveur WebSocket* : activer le serveur,
     l'authentification, copier le mot de passe) ou dans Streamlabs (*Paramètres → Contrôle à distance* → token) ;
   - tu colles le mot de passe et tu **testes la connexion** (en cas d'échec, l'assistant explique quoi vérifier) ;
   - il crée tes boutons à partir de **tes** scènes et sources audio (bouton par scène, micro, son du PC, fin de live,
     curseurs de volume en plus) ;
   - il affiche le **QR code** à scanner avec le téléphone (même Wi-Fi que le PC).
   Tu peux le relancer à tout moment : **⚙️ → 🧭 Assistant de configuration**, ou clic droit sur l'icône.
4. Sur le téléphone, choisis *Ajouter à l'écran d'accueil* : la page s'ouvre alors en plein écran, comme une appli.

Sans l'assistant : **⚙️ → 🔌 Connexions → OBS / Streamlabs** pour l'adresse / le mot de passe, et **📱** pour le QR code.

### 🔽 L'icône en bas à droite

Le serveur tourne **sans fenêtre noire** : une icône Stream Deck apparaît en bas à droite, près de l'horloge.
Sous Windows 11, elle peut être cachée derrière la flèche **^** : fais-la glisser sur la barre des tâches pour la garder visible.
- **Clic gauche** : ouvre le Stream Deck.
- **Clic droit** : Ouvrir le Stream Deck · Connecter un téléphone (QR code) · Paramètres · Assistant de configuration ·
  **Lancer au démarrage de Windows** (case à cocher) · Créer le raccourci sur le Bureau · Ouvrir le journal · Ouvrir le dossier des données · **Quitter**.

Relancer le raccourci alors que le serveur tourne déjà ouvre simplement l'interface (pas de 2e serveur).
Les messages du serveur vont dans `data/journal.log`. Pour voir la console à la place (dépannage), lance
`app/outils/Lancer-avec-console.bat`.

Le mot de passe n'est jamais renvoyé au navigateur (le champ reste vide : laisse-le vide pour garder l'actuel).
Depuis un autre appareil que le PC du serveur, il faut retaper le mot de passe pour changer l'adresse ou le port.

### 📁 Les dossiers

| Dossier / fichier | Contenu |
|---|---|
| `Lancer.bat` | Lancer le serveur (et aider à installer Python s'il manque) |
| `app/aide/installer-python.html` | Guide illustré pour installer Python |
| `app/` | Le programme. **Remplacé en entier** lors d'une mise à jour. |
| `data/` | **Tes fichiers à toi**, créés au premier lancement : `config.json` (boutons, connexion OBS, code d'accès), `affichage.json` (disposition, apparence), `twitch.json` (connexion à ton compte Twitch), `hue.json` (association avec ton pont Philips Hue), `config.sauvegarde.json`, `sons/` (sons du soundboard), `sauvegardes/`, `journal.log` (messages du serveur). Ne les partage pas. |

### ⚙️ Le menu Réglages

- **🔴 Live** : réactions au live, alertes pendant le live, messages automatiques, alertes et objectifs à l'écran.
- **🔌 Connexions** : OBS / Streamlabs, compte Twitch, lampes, sauvegarde, mise à jour, code d'activation. Un voyant montre
  l'état de chaque connexion (vert = connecté, rouge = problème, gris = pas utilisé).
- **🎨 Personnalisation** : apparence, zoom, chat, pages de boutons, colonnes, sons.

Touche une section pour l'ouvrir.

### 💾 Sauvegarder / restaurer ses réglages

Sur le PC : **⚙️ → Connexions → Sauvegarder / restaurer**. Le bouton **Sauvegarder** crée un fichier `mes-reglages-….zip`
(boutons, pages, apparence, sons) dans `data/sauvegardes/` et ouvre le dossier. **Restaurer un fichier** le remet en place,
sur ce PC ou sur un autre ; tes réglages actuels sont d'abord sauvegardés.

- **Inclure mes connexions** ajoute le mot de passe OBS et les connexions Twitch et Hue : garde ce fichier pour toi.
- Sans cette case, il n'y a pas de connexions dedans, mais tes boutons y sont (programmes et commandes compris).
- Ne restaure que des fichiers de confiance : des boutons peuvent lancer des programmes. Ils sont listés avant de valider.

### 🔄 Mettre à jour (sans rien reparamétrer)

**En ligne** : quand une nouvelle version sort, une notification s'affiche près de l'horloge et une pastille verte apparaît
sur ⚙️. Sur le PC : **⚙️ → Mise à jour du Stream Deck → Mettre à jour** (ou clic droit sur l'icône). Rien ne s'installe sans
ton accord. La recherche (au démarrage, puis toutes les 6 heures) interroge GitHub sans envoyer aucune de tes infos ; tu
peux la désactiver au même endroit.

**Avec un fichier** : sur le PC, **⚙️ → Mise à jour du Stream Deck → 📦 Choisir le fichier zip**, prends le `StreamDeck-mobile-….zip` reçu
(sans le décompresser), puis **Mettre à jour maintenant**. Le Stream Deck vérifie la nouvelle version, remplace le
programme, redémarre tout seul et recharge la page. Tes boutons, ta connexion OBS, ton apparence, Twitch et Hue restent
en place, et les téléphones restent connectés. Impossible depuis un téléphone (sécurité).

- Avant chaque mise à jour, l'ancienne version et tes réglages sont sauvegardés dans `data/sauvegardes/` (les 3 dernières).
  **Revenir en arrière** : choisis le zip `programme-….zip` de ce dossier, de la même façon.
  `reglages-….zip` contient tes mots de passe : ne le partage pas.
- N'installe que des zips reçus d'une personne de confiance : une mise à jour remplace le programme.

**À la main** (si ta version n'a pas encore ce bouton, ou si le Stream Deck ne démarre plus) : clic droit sur l'icône ›
**Quitter**, copie le dossier `StreamDeck-mobile` du zip **par-dessus l'ancien** en acceptant de remplacer les fichiers,
puis relance. Ne supprime pas l'ancien dossier : tes réglages sont dans `data/`.

**Donner le programme à quelqu'un** : lance `python app/outils/paquet.py`. Il crée `dist/StreamDeck-mobile-V….zip`
avec le programme et la doc, **sans** ton dossier `data/`, et vérifie qu'aucune de tes infos (mot de passe, code d'accès,
IP, compte Twitch, pont Hue) n'est dedans. La personne aura une configuration de départ neutre à régler dans ⚙️.
Au passage, il met à jour la version de Python que `Lancer.bat` propose d'installer : la **dernière version stable**
(jamais d'alpha, de bêta ou de préversion), lue dans le catalogue officiel de winget.

## 2. Personnaliser (`data/config.json`)

Les modifications sont prises en compte sans redémarrer : il suffit de revenir sur l'appli ou de recharger la page.

```json
"logiciel": "obs",      ← ou "streamlabs"
```

Chaque bouton ressemble à ceci :

```json
{ "label": "Jeu", "icon": "🎮", "color": "#0090ff", "state": "scene:Jeu",
  "action": { "type": "stream", "do": "scene", "scene": "Jeu" } }
```

| Champ | Rôle |
|---|---|
| `label`, `icon`, `color` | Texte, emoji et couleur du bouton |
| `confirm` | `true` = il faut appuyer deux fois (pratique pour le bouton Live) |
| `state` | Allume le bouton selon l'état du stream : `streaming`, `recording`, `scene:NomDeScène`, `muted:NomDeSource` (le bouton est grisé quand la source est coupée) |

### Actions de stream (`"type": "stream"`, identiques pour Streamlabs et OBS)

| `do` | Effet |
|---|---|
| `toggle_stream` / `start_stream` / `stop_stream` | Lancer ou arrêter le live |
| `toggle_record` / `start_record` / `stop_record` | Lancer ou arrêter l'enregistrement |
| `save_replay` / `start_replay` / `stop_replay` | Faire un clip avec le tampon de relecture (le replay buffer doit être démarré) |
| `scene` + `"scene": "Nom"` | Changer de scène |
| `toggle_mute` / `mute` / `unmute` + `"source": "Nom"` | Couper ou rétablir une source audio |
| `toggle_source` / `show_source` / `hide_source` + `"source": "Nom"`, `"scene": "Nom"` | Afficher ou masquer une source (OBS uniquement). Sans `scene` : la scène affichée |

⚠️ Les noms de scènes et de sources doivent être **exactement** ceux de ton logiciel, majuscules comprises. La console, la fenêtre 📱 et l'éditeur de boutons affichent la liste trouvée. En cas d'erreur, le téléphone affiche aussi les noms disponibles.

### 🎚️ Curseurs de volume

Un curseur prend toute la largeur de l'écran :

```json
{ "type": "slider", "label": "Micro", "icon": "🎙️", "color": "#30a46c", "source": "Mic/Aux" }
```

- Fais glisser le curseur pour régler le volume de la piste dans OBS. Il suit la même courbe que le mixeur d'OBS et affiche la valeur en dB.
- Touche l'icône pour couper ou rétablir la piste. Une piste coupée apparaît barrée en rouge.
- Si tu bouges le volume dans OBS, le curseur du téléphone se met à jour tout seul.
- Un curseur grisé veut dire que la source est introuvable : vérifie son nom exact.

### Autres actions

| Type | Exemple |
|---|---|
| `launch` : lancer un programme | `{ "type": "launch", "path": "C:\\Program Files\\...\\app.exe", "args": [] }` (les `.lnk` marchent aussi) |
| `url` : ouvrir un lien ou un protocole | `{ "type": "url", "url": "steam://open/main" }` |
| `hotkey` : raccourci clavier | `{ "type": "hotkey", "keys": "ctrl+shift+f13" }` |
| `cmd` : commande Windows | `{ "type": "cmd", "command": "shutdown /h" }` |
| `hue` : lampes Philips Hue | `{ "type": "hue", "do": "toggle", "target": "group:1" }` (voir plus bas) |
| `multi` : enchaîner plusieurs actions | `{ "type": "multi", "steps": [ {...}, { "type": "wait", "ms": 1000 }, {...} ] }` |
| `later` : minuteur | `{ "type": "later", "id": "fin", "label": "Fin du live", "ms": 120000, "si_scene": "Ending", "steps": [ {...} ] }` |
| `cancel` : annuler un minuteur | `{ "type": "cancel", "id": "fin" }` (sans `id` : tous) |
| *(avancé)* `streamlabs` | `{ "type": "streamlabs", "resource": "StreamingService", "method": "toggleStreaming", "args": [] }` |
| *(avancé)* `obs` | `{ "type": "obs", "request": "SetInputVolume", "data": { "inputName": "Mic/Aux", "inputVolumeDb": -10 } }` |

**Touches disponibles :** `ctrl shift alt win`, lettres et chiffres, `f1`…`f24`, `enter esc tab space`, flèches, `volume_up volume_down volume_mute`, `media_play_pause media_next media_prev`.

### 💡 Astuce F13–F24

Les touches F13 à F24 n'existent pas sur ton clavier, donc elles n'entrent jamais en conflit avec un jeu. Assigne `ctrl+f13`, `ctrl+f14`… comme raccourcis dans Streamlabs (pour une fonction que l'API ne gère pas), Discord, un soundboard, etc., puis crée des boutons `hotkey` qui les déclenchent.

## ✏️ Modifier les boutons sans toucher à config.json

Bouton **✏️** en haut à droite → mode édition :
- **Déplacer** : glisse un bouton ou un curseur de volume (sur téléphone : appui long, puis glisse).
- **Modifier** : touche un bouton → nom, icône, couleur, action, double appui, page.
- **Changer de page** : lâche le bouton sur l'onglet d'une autre page.
- **Dupliquer** : bouton 📄 dans la fenêtre du bouton (choisis la page avant pour le copier ailleurs).
- **Ajouter** : tuile « ＋ Ajouter » à la fin de chaque page. Un **assistant** demande d'abord ce que le bouton doit faire
  (lancer le live, changer de scène, couper le micro, jouer un son, lampes, Multistream, plusieurs actions…), propose les
  scènes et sources d'OBS à toucher, puis ouvre l'éditeur déjà rempli avec un conseil : il ne reste qu'à vérifier et
  enregistrer. « Éditeur complet » (ou la case « Je connais ») pour passer directement à l'éditeur.
- **▶ Essayer** (dans l'éditeur) : lance l'action tout de suite, sans enregistrer, pour vérifier que c'est le bon réglage.
  Pour ce qui agit pour de vrai (live, pub, raid, programme…), une confirmation est demandée avant.
- **Largeur** : en mode ✏️, tire la **poignée ⟷** sur le bord droit d'un curseur ou d'un bouton (ou choisis « Largeur sur
  la grille » dans l'éditeur) : toute la ligne, ou 1 à 4 cases. Deux curseurs de 2 cases l'un après
  l'autre se mettent **côte à côte** ; un bouton de 2 cases fait un gros bouton (pratique pour « Live »).
- **Fenêtres (ordinateur)** : en mode ✏️, chaque fenêtre a une barre : **⠿** pour la glisser dans une autre colonne,
  au-dessus ou en dessous d'une autre (lâchée sur le côté d'une colonne = nouvelle colonne), le choix de ce qu'elle
  affiche (onglets, une page, chat Twitch / YouTube), sa hauteur, les boutons par ligne et ✕ pour la retirer.
  Tire le **bord entre deux colonnes** pour régler leur largeur ; « ＋ Fenêtre » et « ＋ Colonne » pour en ajouter.
- **Icônes** : tape un mot (micro, feu, pause, pizza, cœur…) dans la recherche au-dessus des icônes.
- **📄 Page toute prête** (barre du mode édition, ou ⚙️ › Pages) : crée une page entière remplie avec ce qui est trouvé
  dans OBS et tes appareils : Débutant (live, enregistrement, clip, micro, son du PC, scènes), Mes scènes, Table de
  mixage, Modération Twitch, Ambiance lumières, Soundboard, Multistream. Tout reste modifiable ensuite.
- **Nouvelle scène dans OBS** : le Stream Deck le remarque et propose de créer son bouton (« Créer », « Plus tard » ou
  « Ne plus proposer »). Rien n'est ajouté sans ton clic.
- **Quand un bouton échoue**, le message explique quoi faire et propose la réparation : « Modifier ce bouton »,
  « Connexion OBS », compte Twitch, lampes… selon l'erreur.
- **Pages** : ajouter / renommer / supprimer dans ⚙️ → Personnalisation.

Actions disponibles dans l'éditeur : live, enregistrement, replay, scène, couper/rétablir une source, **afficher/masquer une source**,
raccourci clavier, lien web, **son**, **minuteur**, **plusieurs actions** (à la suite ou en même temps). **Lancer un programme** et **commande** : uniquement depuis le navigateur du PC du serveur (sécurité).
Lampes Philips Hue (pont associé) : voir « 💡 Lampes Philips Hue ».
Actions Twitch (compte connecté) : marqueur, pub, vider le chat, modes du chat on/off, raid, message, annonce.
Les requêtes OBS ou Streamlabs brutes se font toujours dans config.json ; l'éditeur les conserve, y compris au milieu d'un
bouton à plusieurs actions ou d'un minuteur.

### 🧩 Plusieurs actions avec un seul bouton

Dans l'éditeur, choisis **Plusieurs actions**, puis **＋ Ajouter une action** (20 maximum). Exemple « Be back » :
changer de scène, couper le micro, lampes en bleu, message dans le chat. ↑ ↓ changent l'ordre et **⏳ Attendre** ajoute une
pause (60 s maximum). Si une action échoue, les suivantes ne sont pas lancées et le téléphone affiche laquelle a échoué.

En haut de la liste, choisis **⬇️ À la suite** (une action après l'autre) ou **⚡ En même temps** : toutes les actions partent
ensemble (ex. un son + les lampes + une scène, sans attendre que le son soit fini). En même temps, « Attendre » ne décale rien
et une action qui échoue n'empêche pas les autres.

### ⏲️ Minuteurs : faire quelque chose plus tard

Action **⏲️ Faire plus tard (minuteur)** : un nom, une durée (12 h maximum) et ce qu'il faut faire à la fin. Le compte à
rebours s'affiche en haut de l'écran et le bouton reste allumé pendant ce temps. Exemple « Ending » avec **Plusieurs actions** : scène de fin, puis un minuteur de 2 minutes qui arrête le live.
- **Seulement si on est encore sur la scène…** : si tu as changé de scène entre-temps, rien ne se passe.
- **✋ Annuler un minuteur** : un minuteur précis, ou tous ceux en cours.
- Fermer le Stream Deck sur le PC annule les minuteurs en cours.

### 👁️ Afficher ou masquer une source d'OBS

Action **👁️ Afficher / masquer une source** : webcam, cadre, image, texte, groupe… Choisis la scène (ou « Celle affichée à ce
moment-là ») puis la source. Le bouton est allumé quand la source est visible. OBS Studio uniquement.

### 🎵 Soundboard (bêta)

Cette partie est encore en test : essaie-la avant ton live, surtout la sortie « Dans OBS ».

Action **Jouer un son** : ajoute un fichier MP3 ou WAV (20 Mo maximum), même depuis le téléphone, et règle son volume.
**21 sons sont inclus** (applaudissements, ba dum tss, trombone triste, corne de stade, criquets, buzzer…), créés pour le
Stream Deck et libres de droits. Pour les avoir tous d'un coup : ⚙️ → Personnalisation → Sons du soundboard → **Créer une
page « Sons »**. Le bouton reste allumé pendant la lecture ; **Arrêter tous les sons** coupe tout. Pour écouter ou
supprimer des sons : ⚙️ → Personnalisation → Sons du soundboard.

#### Où sortent les sons, et comment les garder hors de la VOD

Dans ⚙️ → Personnalisation → Sons du soundboard :

- **Sur ce PC** (par défaut, Windows) : mélangés au son du PC du Stream Deck. OBS ne peut pas les séparer : ils sont aussi
  dans la VOD.
- **Dans OBS** (OBS Studio) : le Stream Deck ajoute une source « Soundboard (Stream Deck) » à tes scènes et OBS joue les sons
  lui-même, même s'il est sur un autre PC. Tu choisis leurs **pistes audio** (la 6 au départ).

Pour des sons **dans le live mais pas dans la VOD** : coche la piste de ton live et pas celle de ta VOD. Le Stream Deck lit ces
pistes dans OBS et te prévient si quelque chose ne va pas. Dans OBS, il faut une piste à part pour la VOD : Paramètres ›
Sortie (mode avancé) › Streaming › **Piste VOD Twitch**.

À savoir : OBS joue un seul son à la fois. Règle le volume dans le Stream Deck plutôt que dans le mixeur d'OBS. Si les sons ne
partent pas, autorise Python dans le pare-feu de ce PC (réseau privé). « Jouer aussi sur ce PC » te permet de t'entendre, mais
si OBS capte le son de ce PC, les sons reviennent dans la VOD. **Retirer d'OBS** enlève la source.

Chaque modification réécrit config.json ; la version précédente est gardée dans **config.sauvegarde.json**
(elle contient aussi le mot de passe OBS : ne la partage pas).

## 🖥️ Sur un PC ou une tablette (affichage personnalisable)

La même adresse fonctionne dans un navigateur d'ordinateur. Au-delà de 900 px de large, l'affichage passe
automatiquement en **mode ordinateur** : des colonnes côte à côte, avec un ou plusieurs panneaux empilés dans chaque
colonne (ex. Stream en haut, Audio en dessous, et le chat dans une 2e colonne).

Bouton **⚙️** (en haut à droite) → **🎨 Personnalisation** :
- **Disposition** : automatique, téléphone (onglets) ou ordinateur (colonnes).
- **Zoom** de toute la page (50 à 250 %), réglé à part pour le mode téléphone et le mode ordinateur.
  Clavier : `+` / `-`, `0` pour revenir à 100 %.
- **Plein écran** (masque les barres du navigateur) : bouton ⛶ ou touche `F`.
- **Colonnes et panneaux** : largeur de chaque colonne ; pour chaque panneau, le contenu (onglets, une page, chat Twitch),
  la hauteur (selon le contenu ou « remplir ») et le nombre de boutons par ligne. ↑ ↓ pour empiler, ⇐ ⇒ pour changer
  de colonne. Modèles prêts : « Onglets + chat », « Stream / Audio + chat », « Toutes les pages + chat ».
- **Apparence** (marche aussi sur téléphone) :
  - **Thèmes prêts** : Sombre, Noir total (écrans OLED), Clair, Twitch, Néon, Océan, Forêt, Braise.
  - **Couleurs** : fond, panneaux, texte, accent et couleur des boutons sans couleur (le thème devient « Perso »).
  - **Titre** affiché en haut de l'écran et **police** (standard, arrondie, condensée style jeu, Impact…).
  - **Style des boutons** : Relief, Plat, Dégradé, Contour ou Néon ; arrondi des coins, espace entre les boutons,
    taille des icônes et du texte, icônes et/ou noms masquables, noms en MAJUSCULES.
  - **Fond d'écran** : couleur unie, halo de la couleur d'accent ou image (lien http/https, avec réglage pour
    l'assombrir) ; option « panneaux transparents » (effet verre).
  - « Apparence par défaut » remet tout comme au départ.
- **Chat Twitch** : chaîne par défaut, taille du texte, heure des messages, onglet « Chat » sur téléphone.

Tout est **sauvegardé sur le PC** dans `affichage.json` : en rouvrant la page (même depuis un autre navigateur),
tu retrouves ta disposition. Seul le choix « Disposition » reste propre à chaque appareil.

### 📱 Chat et boutons ensemble sur le téléphone

**⚙️ → Personnalisation → Chat → Chat et boutons sur le même écran** (ou le bouton « 🎛️ + 💬 » de l'onglet Chat). Glisse la
petite barre pour régler la taille du chat. Il se place en bas ou en haut, et à côté des boutons en paysage.

### 📊 Santé du live

Touche **OBS** en haut de l'écran : débit envoyé, images perdues, encodage, processeur et place libre sur le disque du PC de
stream, avec un conseil quand quelque chose ne va pas. Le point devient orange (à surveiller) ou rouge (les spectateurs
le voient). Les mesures s'affichent pendant un live ou un enregistrement, avec OBS Studio uniquement.

### 🔔 Alertes pendant le live

Un bandeau rouge s'affiche et le téléphone vibre (Android) si OBS ou le PC ne répond plus pendant un live ou un
enregistrement, ou si ton micro est coupé depuis plus de 10 secondes en live, ou si le live lague (OBS Studio). Bip en option. Réglages et test :
⚙️ → 🔴 Live → Alertes pendant le live. La page doit rester ouverte, et le micro doit être utilisé par un bouton ou
un curseur.

### 💬 Chat Twitch

Le chat s'affiche en direct dans l'onglet « Chat » du téléphone et dans un panneau en mode ordinateur. Tape le nom
d'une chaîne dans le champ au-dessus du chat (ou mets-la par défaut dans ⚙️). Sans compte, le chat est en lecture seule.
Il faut que l'appareil ait accès à Internet (connexion directe à Twitch).

- **Émotes** : celles de Twitch, et aussi celles de **7TV, BetterTTV et FrankerFaceZ** (globales + celles de la chaîne),
  affichées comme sur Twitch avec l'extension. Passe le doigt ou la souris sur une émote pour voir son nom.
- **Mentions** : les `@pseudo` sont mis en avant. Un message qui **te** mentionne (ton compte connecté ou la chaîne
  du chat), ou qui répond à ton message, est surligné en rouge.
- Les **liens** sont cliquables (ils s'ouvrent dans un nouvel onglet).

#### Écrire et modérer : connecter ton compte Twitch

**⚙️ → Compte Twitch → Se connecter à Twitch** : un code s'affiche. Ouvre twitch.tv/activate (sur le PC ou le
téléphone), connecte-toi et valide le code. Ton mot de passe Twitch ne passe jamais par le Stream Deck, et le jeton
de connexion reste sur le PC (`data/twitch.json`), jamais envoyé au téléphone.

Ensuite, dans le chat :
- **Écrire** dans la barre en bas du chat (Entrée pour envoyer).
- **Bouton 😀** : emojis, émotes Twitch (globales et de la chaîne ; celles des abonnés seulement si tu es abonné) et
  émotes 7TV / BTTV / FFZ, avec une recherche. Touche-en une pour l'ajouter au message.
- **Tape `@`** : les pseudos des gens qui ont parlé dans le chat sont proposés (Tab ou Entrée pour choisir, ↑ ↓ pour
  changer, ou touche le pseudo).
- **Touche un message** : répondre, mentionner, supprimer le message, timeout (1 min, 10 min, 1 h, 24 h), bannir,
  débannir, shoutout.
- **Bouton 🛡️** : mode lent, followers / abonnés / émotes seulement, messages uniques, annonce, vider le chat.
  Sur **ta** chaîne en plus : **raid** (et l'annuler), **marqueur**, **pub** 30/60/90 s.
- **Commandes** comme sur Twitch : `/ban pseudo raison`, `/unban`, `/timeout pseudo 600`, `/slow 30`, `/slowoff`,
  `/followers`, `/subscribers`, `/emoteonly` (et leurs versions `…off`), `/clear`, `/announce texte`, `/so pseudo`,
  `/raid chaîne`, `/unraid`, `/marker`, `/commercial 60`.

Pendant le live, le nombre de **spectateurs** (👁) s'affiche en haut à côté de la durée du live (mis à jour
environ chaque minute par Twitch), et la durée du live est celle de Twitch. C'est la chaîne du chat (⚙️ › Chat Twitch)
qui compte : tu peux être connecté avec un compte modérateur et suivre le live d'une autre chaîne.

La modération marche sur ta chaîne et sur celles où ton compte est modérateur. Tu peux aussi créer des **boutons
Twitch** avec ✏️ (marqueur, pub, raid vers une chaîne, mode lent on/off, émotes seulement, vider le chat, message, annonce…).

⚠️ Toute personne qui a le code d'accès du Stream Deck peut utiliser ces actions avec ton compte : garde ce code pour toi.

**Première fois seulement (pour la personne qui distribue le programme)** : la connexion utilise une « appli » Twitch.
Crée-la gratuitement sur [dev.twitch.tv/console/apps](https://dev.twitch.tv/console/apps) : URL de redirection
`http://localhost`, catégorie *Chat Bot*, type de client **Public**. Colle le *Client ID* dans ⚙️ → Compte Twitch, ou
directement dans `app/twitch.py` (`DEFAULT_CLIENT_ID = "..."`) avant de faire le paquet : les autres n'auront alors
rien à régler. Un Client ID n'est pas secret.

## 💡 Lampes Philips Hue

Il faut un **pont Hue** branché sur la même box que le PC du serveur. Tout reste dans ton réseau, sans compte Philips.

1. **⚙️ → Lampes Philips Hue → 🔍 Chercher le pont** (ou tape son adresse IP : appli Hue › Réglages › ton pont).
2. Clique sur **Associer**, puis appuie sur le **gros bouton rond** du pont dans la minute.
3. Crée tes boutons avec **✏️ → ＋ Ajouter**, en choisissant une lampe, une pièce ou toutes les lampes :
   - **Allumer / éteindre** (le bouton reste allumé tant que la lampe l'est), allumer, éteindre ;
   - **Scène Hue** (celles créées dans l'appli Hue), **couleur**, **blanc** chaud / neutre / froid, **luminosité** précise ;
   - **Clignoter** (alerte, durée au choix de 1 à 60 s ; 15 s par défaut) et **arc-en-ciel** ;
   - **Curseur de lampe** : fais glisser pour la luminosité (0 = éteint), touche l'icône pour allumer / éteindre,
     et la petite **roue colorée** pour ouvrir le cercle chromatique (couleur, luminosité, blancs ; lampes couleur).

Pour changer les lampes en même temps que la scène OBS, choisis **Plusieurs actions** avec ✏️. Dans config.json :

```json
{ "type": "multi", "steps": [
  { "type": "stream", "do": "scene", "scene": "Jeu" },
  { "type": "hue", "do": "color", "target": "group:1", "color": "#9147ff", "bri": 60 } ] }
```

`target` : `light:N` (lampe), `group:N` (pièce ou zone), `group:0` (toutes). Crée d'abord le bouton avec ✏️ pour trouver
le bon numéro ou l'identifiant de scène dans config.json.

La recherche interroge d'abord ton réseau local ; si rien ne répond, elle demande l'adresse au service de découverte de
Philips (discovery.meethue.com). La clé du pont reste dans `data/hue.json`, jamais envoyée au téléphone. Si le pont
change d'adresse IP, le Stream Deck le recherche tout seul.

## 🔑 Code d'activation

Le Stream Deck a besoin d'un **code d'activation** pour fonctionner. Sans code, ou quand il a expiré, tout est bloqué
(sauf la mise à jour).

- Demande ton code à la personne qui t'a fourni le Stream Deck, puis colle-le sur l'écran de blocage.
- Un code peut durer de 1 mois à toujours, et être réservé à un PC : on te demandera alors l'**identifiant de ce PC**,
  affiché sur l'écran de blocage et dans ⚙️ › Code d'activation.
- Pour prolonger : ⚙️ › **Code d'activation** › colle le nouveau code.

## ▶️ Chat YouTube (live en même temps que Twitch)

Si tu es en live sur YouTube en même temps que sur Twitch :

1. Tape ton `@pseudo` YouTube (ou le lien de ta chaîne) en haut du chat YouTube, comme pour Twitch, ou dans
   ⚙️ › Personnalisation › **Chat** › **Chaîne YouTube**. Le ▶ devient rouge quand tu es en live.
2. Le chat YouTube a son propre chat, séparé de Twitch :
   - sur téléphone : onglet **▶ YouTube** en bas (à côté de « 💬 Chat ») ;
   - sur ordinateur : ⚙️ › Personnalisation › **Colonnes et panneaux** › ajoute un panneau **▶ Chat YouTube**.
   Super Chats, nouveaux membres et abonnements offerts apparaissent en encadré. Le bouton ↗ ouvre le chat sur YouTube.
3. Dans ⚙️ › **Réactions au live**, tu peux réagir à un **Super Chat** (à partir d'un montant), un **nouveau membre** ou
   des **abonnements offerts**.

- Aucun compte à connecter : le PC lit le chat public. Le live est recherché chaque minute tant qu'un chat est ouvert ou
  qu'une réaction YouTube est activée.
- Lecture seule : pour écrire ou modérer sur YouTube, passe par YouTube.
- Le montant d'un Super Chat est comparé tel quel, quelle que soit la monnaie (5 = 5 € ou 5 $).
- Ça passe par l'interface interne de YouTube (pas d'API officielle) : si YouTube change son site, il faudra une mise à jour.

## ⚡ Réactions au live

Un sub, des subs offerts, des bits, un raid, un **follow**, des **points de chaîne**, un Super Chat YouTube ou l'arrivée de quelqu'un dans le chat lancent une action tout seuls : séquence de couleurs sur tes lampes, son, scène…

1. ⚙️ › 🔴 Live › **Réactions au live** › **＋ Ajouter une réaction**.
2. Choisis à quoi réagir (bits, subs, raid, arrivée, YouTube), puis **coche** ce qui t'intéresse : paliers de 100, 500, 1 000,
   5 000, 10 000 bits ; nouvel abonnement, réabonnement, sub Prime, 1 / 5 / 10 / 20 / 50 subs offerts ; raids de 1, 10, 50, 100 personnes…
3. Choisis quoi faire : **💬 remercier dans le chat** (un message tout prêt pour chaque palier, que tu peux changer),
   faire clignoter les lampes, jouer un son. **✨ Créer** fait toutes les réactions d'un coup.
4. ✏️ sur une réaction pour la modifier, **▶ Essayer** la lance tout de suite, sans attendre un vrai sub.
   (« Éditeur complet » dans l'assistant = créer une seule réaction à la main.)

**💬 Écrire dans le chat (Twitch seulement)** : la réaction peut envoyer un message avec ton compte Twitch connecté
(⚙️ › Compte Twitch), seul ou avec une action. Remplacé tout seul : `{pseudo}`, `{n}` (nombre de bits, de subs offerts, de
personnes du raid) et `{mois}` (mois d'abonnement). Ex. « Merci {pseudo} pour tes {mois} mois d'abonnement ! 💜 ».
Pour les subs, tu peux réagir seulement aux **nouveaux abonnements**, aux **réabonnements** ou aux **subs Prime**.
YouTube : le Stream Deck lit le chat mais ne peut pas y écrire.

- Le PC lit ton chat Twitch : aucune connexion de compte, et la page peut être fermée. Le Stream Deck doit être lancé sur le PC.
- La chaîne écoutée est celle du chat (⚙️ › Personnalisation › Chat).
- **Séquence de couleurs** : 1 à 8 couleurs, puis la lampe revient comme avant. Elle existe aussi pour les boutons normaux.
- **🚀 Raid** : `{jeu}` dans le message = la catégorie de la personne qui te raid (ex. « Il/elle était sur {jeu} »).
  Coche « 📣 Shoutout automatique » pour faire un /shoutout Twitch vers la chaîne qui te raid (après le merci).
- Plusieurs paliers (100 bits, 1000 bits…) : seul le plus haut atteint se lance. 10 subs offerts d'un coup = une seule réaction.
- **💜 Follows et 🎁 points de chaîne** : demandent ton compte Twitch connecté (⚙️ › Compte Twitch). Les points de chaîne
  demandent le compte **du streameur** (pas un compte modo) et une chaîne Affiliée ou Partenaire. Tu peux réagir à une seule
  récompense (ex. « Lire mon message ») ou à toutes. Si tu étais déjà connecté avant cette version, **déconnecte-toi puis
  reconnecte-toi** une fois pour donner les nouvelles autorisations.
- `{message}` = ce que la personne a écrit avec ses bits, sa récompense de points de chaîne ou son Super Chat.
- **👋 Arrivée dans le chat** (Twitch ou YouTube) : se lance au **premier message** de chaque personne pendant le live.
  Twitch et YouTube ne signalent pas les spectateurs qui ne parlent pas. Toi et les bots connus (Nightbot, StreamElements…)
  ne comptez pas, et tu peux ajouter des pseudos à ignorer. **Seulement ces pseudos** : la réaction ne se lance que pour
  eux (ex. faire clignoter tes lampes quand ton modo arrive, une fois par live). Sur Twitch, tu peux réagir **seulement aux tout nouveaux**
  (leur tout premier message sur ta chaîne). Une **pause** (60 s par défaut) évite que la réaction tourne en boucle au
  début du live. Avec l'action « Twitch › Écrire dans le chat », `{pseudo}` est remplacé par son nom :
  « Bienvenue {pseudo} ! ». La liste des personnes déjà vues repart de zéro à chaque nouveau live.

## 🗣️ Lire un texte à voix haute

Action **🗣️ Lire un texte à voix haute** (boutons et réactions) : la voix de Windows lit ton texte, par exemple
« {pseudo} dit : {message} » sur une récompense de points de chaîne, des bits ou un Super Chat.
- Les liens ne sont pas lus, le texte est raccourci (80, 200 ou 300 lettres) et les répétitions (« aaaaaaa ») coupées.
- Vitesse et volume réglables. La voix se change dans Windows (Paramètres › Heure et langue › Voix).
- Le son sort comme le soundboard : par ce PC ou par OBS (⚙️ › Sons), pour choisir s'il va dans le live et la VOD.

## 🎯 Objectifs à l'écran (barre dans OBS)

Une barre « 12 / 20 subs » qui se remplit toute seule pendant le live.
1. ⚙️ › **🎯 Objectifs à l'écran** › **＋ Nouvel objectif** : titre, ce qui compte (subs, bits, follows, Super Chat YouTube
   ou un compteur à toi), objectif, couleur, style (barre épaisse, fine, néon).
2. **🎬 Ajouter dans OBS** : la source « Objectif : … (Stream Deck) » arrive dans la scène affichée, place-la où tu veux.
   (Streamlabs : source Navigateur 900 × 170 avec **📋 Copier l'adresse**.)
3. Corrige à la main avec **＋1** ou ✏️, ou fais des boutons : **🎯 Objectif : ajouter / mettre une valeur / remettre à zéro**.
Décocher un objectif le cache dans OBS sans le supprimer. Les follows demandent ton compte Twitch connecté.

## 📊 Sondages, 🔮 prédictions et 🎬 clips Twitch

Avec ton compte Twitch connecté (compte **du streameur**, chaîne Affiliée ou Partenaire pour les sondages et prédictions) :
- Menu 🛡️ du chat › **📊 Sondage…** / **🔮 Prédiction…** : lancer, suivre les votes en direct, terminer, fermer les votes,
  choisir la réponse gagnante ou annuler (les points sont rendus).
- **🎬 Créer un clip** (menu du chat ou bouton) : clip des 30 dernières secondes du live ; le bouton peut aussi en
  envoyer le lien dans le chat.
- Boutons : action **Twitch › Créer un clip / Lancer un sondage / Lancer une prédiction** (question et réponses enregistrées).

## 🤖 Commandes du chat (!discord, !reseaux…)

⚙️ › 🔴 Live › **Commandes du chat** › **＋ Nouvelle commande** : quand quelqu'un écrit la commande dans ton chat Twitch,
le Stream Deck répond tout seul avec ton compte Twitch connecté (le PC lit le chat, même page fermée).
- Idées toutes prêtes : !discord, !reseaux, !planning, !so, !lurk. Autres noms possibles (ex. !disco).
- Réponse : `{pseudo}` = qui a écrit la commande, `{cible}` = le mot qui suit (« !so unami » → unami),
  `{jeu}` = la catégorie Twitch de {cible} (jeu de son live en cours ou de son dernier live).
- **Qui peut l'utiliser** : tout le monde, abonnés, VIP ou modérateurs. **Pause anti-spam** : aucune à 15 min.

## 💬 Chat à l'écran (OBS)

⚙️ › 🔴 Live › **Chat à l'écran** : ton chat sur le stream, sur fond transparent. Choisis **Twitch, YouTube ou les deux**
(petit carré violet ou rouge devant chaque message), la taille du texte, le nombre de messages, s'ils disparaissent,
le fond (bulle sombre ou texte avec ombre), la couleur des pseudos, les badges, et les pseudos à cacher (bots).
Les commandes (!…) sont cachées si tu veux. **🎬 Ajouter dans OBS** la met dans la scène affichée (500 × 700) ;
les changements de réglages s'appliquent tout seuls dans OBS.

## 📊 Résumé de fin de live

⚙️ › 🔴 Live › **Résumé de fin de live** : coche « Faire un résumé de chaque live ». À la fin du live : durée, pic de
spectateurs, subs, bits, follows, raids, récompenses, Super Chat et nombre de personnes qui ont parlé.
**Discord (facultatif)** : colle l'adresse d'un webhook de ton serveur (Paramètres du salon › Intégrations › Webhooks) ;
le résumé y est posté tout seul, **🧪 Envoyer un test** pour vérifier. Les 5 derniers résumés restent visibles dans ⚙️.

## 🎞️ Alertes à l'écran (GIF dans OBS)

Un GIF, un texte (« **Pseudo** vient de s'abonner ! ») et une animation (confettis, cœurs, étoiles, diamants, fusées, feu,
pluie de pièces) s'affichent sur ton stream, avec un son si tu veux. **Pas de fond vert** : c'est une source navigateur
transparente, comme les alertes de StreamElements ou Streamlabs.

1. ⚙️ › **🎞️ Alertes à l'écran** › **➕ Ajouter dans OBS** : la source « Alertes (Stream Deck) » est mise en haut de chaque scène.
   (Streamlabs ou autre logiciel : ajoute une source « Navigateur » 1920 × 1080 avec l'adresse donnée, et ne la montre pas en live.)
2. **🎉 Tester une alerte** : elle apparaît dans OBS et dans l'aperçu.
3. Ajoute tes GIF, images ou petites vidéos (GIF, PNG, WEBP, JPG, MP4, WEBM, 20 Mo maximum), ou colle un lien Giphy / Tenor.
4. Utilise-les :
   - **Réactions au live** : coche « 🎞️ Alerte à l'écran » dans l'assistant (un texte et une animation adaptés à chaque palier).
   - **Boutons** : action **🎞️ Afficher une alerte** (ex. un GIF « GG » ou « Pause »).
   - **🔁 Rejouer la dernière alerte** (action de bouton, ou bouton dans ⚙️ › Alertes à l'écran) : remontre la dernière
     alerte avec le même pseudo et le même son, si OBS l'a ratée. Les alertes sont oubliées quand le Stream Deck redémarre.

Réglages de chaque alerte : GIF, animation, texte (`{pseudo}` en couleur, `{n}`, `{mois}`, `{message}`), durée, taille, position, entrée
(zoom, glisse, rebond, fondu), couleurs, son. Le son est joué **par OBS** : règle son volume et ses pistes dans le mixeur d'OBS.
Plusieurs alertes d'affilée passent l'une après l'autre. L'adresse de la page ne donne accès qu'aux alertes ; « 🔑 Nouvelle
adresse » la change si elle a été vue par erreur.

## 📅 Messages automatiques dans le chat

Des messages écrits tout seuls dans ton chat Twitch : tes réseaux, un rappel de follow, ou un **partenariat sur une soirée
précise** (code promo toutes les 20 minutes de 20 h à 23 h).

1. Connecte ton compte Twitch (⚙️ › Compte Twitch).
2. ⚙️ › **📅 Messages automatiques** › **＋ Ajouter**, pars d'un exemple (partenariat, réseaux, follow, Discord, chaque semaine).
3. Écris un ou plusieurs messages (un par ligne, envoyés **à tour de rôle**, 10 maximum).
4. **Quand** : 🔴 pendant tes lives · 📅 à une date précise (début, fin facultative) · 🔁 chaque semaine (jours + heures).
   Pour une date ou chaque semaine, coche « seulement si je suis en live » si tu veux.
5. **Fréquence** (toutes les X minutes, ou une seule fois) et **délai** avant le premier message.

Une phrase résume ce qui va se passer. C'est le PC qui envoie : la page peut être fermée, mais le Stream Deck doit tourner.
La liste montre le prochain envoi, et **📤 Envoyer** envoie le message suivant tout de suite. Au moins 2 minutes entre deux
messages, et jamais de commande du chat (/…).

## 💡 Lampes LSC / Smart Life (alpha expérimental)

> 🧪 **Alpha expérimental** : testé sur une seule lampe. Ça peut ne pas marcher avec la tienne, ou changer dans une prochaine version.

Lampes **Wi-Fi** LSC Smart Connect (Action) et autres lampes de l'appli Smart Life (système Tuya, protocole 3.5). Le Stream Deck
leur parle directement sur le Wi-Fi de la maison ; Internet ne sert qu'à récupérer leur clé, une seule fois.

**Pour utilisateurs avancés** : il faut créer un compte développeur gratuit sur un site en anglais (environ 15 minutes).

1. Sur le PC : **⚙️ → Lampes LSC / Smart Life → 🔎 Ma lampe est-elle compatible ?** (sans compte, même si elle est encore dans l'appli LSC).
2. Si oui, suis le guide (bouton **🖼️ Ouvrir le guide en images**) : lampe dans l'appli **Smart Life**, puis compte sur iot.tuya.com.
3. Colle l'**Access ID** et l'**Access Secret**, puis **🔍 Trouver mes lampes**. Coche « Mémoriser » (par défaut) : ils sont gardés sur ce PC, chiffrés par Windows, et la prochaine lampe s'ajoute sans les retrouver (champs laissés vides). « Les oublier » dans ⚙️ les efface.
4. Crée tes boutons avec **✏️ → ＋ Ajouter** : allumer / éteindre, couleur, blanc, luminosité, clignoter, curseur de lampe
   (luminosité, et cercle chromatique avec la petite roue colorée).

- **Lampadaire en deux parties** (LSC Floor Lamp) : la **tige** et la **base** sont proposées à part, en plus de la lampe entière.
  Le cercle chromatique d'un curseur de la lampe entière permet aussi de choisir **Tout / Tige / Base**.
- Si tu réassocies une lampe, sa clé change : refais l'étape 3 (**＋ Nouvelle lampe / nouvelle clé**). Tes boutons restent valables.
- L'essai gratuit « IoT Core » de Tuya expire : les lampes déjà ajoutées continuent de marcher. Prolonge-le seulement pour en ajouter.
- Pas encore gérés : les lampes plus anciennes (protocoles 3.1 à 3.4), les modèles Zigbee, les scènes de Smart Life et l'arc-en-ciel.
- Dans config.json, la cible s'écrit `lsc:…` (ou `lsc:all` pour toutes, `lsc:…-tige` / `lsc:…-base` pour un lampadaire), avec le même type d'action `hue`.
- Les clés restent dans `data/tuya.json`, jamais envoyées au téléphone.

## ⌨️ Raccourcis d'OBS et de ses plugins

Dans l'éditeur d'un bouton (✏️), action **« Raccourci d'OBS ou d'un plugin »** : la liste vient de ton OBS (OBS connecté),
plugins compris. Ça marche même si OBS est sur un autre PC, et même si aucune touche n'est réglée dans OBS.

- Raccourcis liés à une source (couper le son, afficher un élément…) : indique la source concernée.
- Un plugin qui ne déclare pas ses raccourcis dans OBS (Paramètres › Raccourcis clavier) n'apparaît pas dans la liste.

## 📡 Plugins Aitum (Multistream, Vertical)

**Aitum Stream Suite** (le nouveau plugin qui remplace Multistream) est aussi reconnu pour démarrer / arrêter tes plateformes : le Stream Deck essaie d'abord Stream Suite, puis l'ancien Multistream.

Certains plugins ont leurs propres boutons dans OBS, et le bouton « Démarrer le streaming » ne les lance pas.
Le Stream Deck sait piloter ces deux plugins (éditeur d'un bouton › groupe **Plugins OBS : Aitum**) :

- **Aitum Multistream** : démarrer, arrêter, ou démarrer / arrêter une plateforme (Twitch, YouTube, TikTok…) ou
  **toutes les plateformes du plugin** d'un coup. La liste vient du plugin. Le bouton s'allume quand la plateforme est en live.
  Le live principal d'OBS reste sur « Live : démarrer / arrêter » : pour tout lancer d'un appui, combine les deux (🧩).
- **Aitum Vertical** : live vertical, enregistrement vertical, clip vertical (backtrack), scène verticale.
- **Aitum Stream Suite** (remplaçant des deux) : les boutons « Vertical » marchent aussi (scène verticale, enregistrement,
  backtrack). Le live vertical se lance avec un bouton Multistream (choisis la plateforme verticale).

Les autres plugins se pilotent par leurs raccourcis (ci-dessus) quand ils en déclarent. obs-websocket ne permet pas de
découvrir tout seul les commandes des plugins : chaque plugin est ajouté à la main. Dis-moi lesquels tu utilises.

## 🎓 Visite guidée

Au premier lancement, après l'assistant de configuration, une visite guidée montre chaque partie de l'écran (boutons,
pages, chat, voyant OBS, ✏️, 📱, plein écran) puis les menus des réglages (Live, Connexions et Personnalisation).
Elle se relance depuis ⚙️ › **🎓 Visite guidée** (aussi proposée dans la fenêtre d'accueil d'un nouvel appareil).
Flèches ← → du clavier pour avancer, Échap pour quitter.

## ✨ Nouveautés et mises à jour

À l'ouverture, une fenêtre montre ta version, ses nouveautés et s'il existe une mise à jour (une fois par session du
navigateur). Coche « Ne plus afficher avant la prochaine version » pour la cacher. Elle se rouvre depuis
⚙️ › Mise à jour du Stream Deck › ✨ Nouveautés.

## 📨 Signaler un bug ou proposer une idée

⚙️ › **Signaler un bug / une idée** : ouvre le formulaire sur la page GitHub du Stream Deck, avec ta version déjà remplie.
Il faut un compte GitHub (gratuit). Le message est **public** : n'y mets jamais ton mot de passe OBS, ton code d'activation
ni ton code d'accès.

## 3. Sécurité

- Le téléphone ne peut déclencher **que les boutons de config.json**. Il ne peut pas envoyer de commande arbitraire au PC.
- Un code d'accès est généré au premier lancement (champ `token` de `data/config.json`). Efface-le pour en générer un nouveau.
- N'ouvre **pas** le port 8765 sur ta box : le système est fait pour ton réseau local uniquement.

## Problèmes fréquents

| Problème | Solution |
|---|---|
| Le téléphone n'arrive pas à se connecter | Vérifie que le PC et le téléphone sont sur le même Wi-Fi, puis autorise Python dans le pare-feu Windows (réseau privé) |
| Le voyant Streamlabs/OBS est rouge | Touche le voyant pour voir l'erreur : logiciel fermé, télécommande désactivée, ou token/mot de passe faux |
| Les lampes Hue ne répondent pas | ⚙️ › Lampes Philips Hue affiche l'erreur. Vérifie que le pont est allumé et sur la même box ; au besoin, « Oublier ce pont » puis associe-le à nouveau |
| « scène introuvable » | Corrige le nom dans config.json : le message liste les noms disponibles |
| Je ne vois pas l'icône en bas à droite | Clique sur la flèche **^** près de l'horloge (Windows 11 range les nouvelles icônes là) |
| L'antivirus (Avast, AVG…) a supprimé `Lancer.bat` | Restaure-le depuis la quarantaine et ajoute-le aux exceptions. Ou installe Python (guide `app/aide/installer-python.html`) puis lance une fois `app\outils\Lancer-avec-console.bat` et crée le raccourci depuis l'icône (clic droit › Créer le raccourci sur le Bureau) |
| « Python n'a pas le module SSL » / « unknown url type: https » | Le Stream Deck corrige ça tout seul pour Anaconda. Sinon, installe Python depuis python.org |
| Le serveur ne démarre pas | Lance `app/outils/Lancer-avec-console.bat` pour voir l'erreur, ou ouvre `data/journal.log` |
| Un bouton de lancement ne fait rien | Vérifie le chemin du .exe (clic droit sur le raccourci → *Ouvrir l'emplacement du fichier*) |
