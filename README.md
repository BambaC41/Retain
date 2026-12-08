# retain

Outil en ligne de commande qui scanne une arborescence, applique une
politique de rétention écrite en JSON et nettoie les fichiers trop anciens.
Simulation par défaut : rien n'est jamais supprimé sans `--apply`.

## Installation

```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

(macOS/Linux : `python3 -m venv .venv` puis `source .venv/bin/activate`.)

## Générer un bac à sable de test

`retain.py` ne doit jamais être lancé avec `--apply` ailleurs que sur un
bac à sable généré. `make_tree.py` en fabrique un, avec des logs anciens et
récents, un fichier protégé et un lien symbolique :

```powershell
python make_tree.py sandbox --seed 7
```

## Exemple de commande et de sortie

```powershell
python retain.py sandbox --policy config.example.json
```

```
INFO: racine OK
retain - racine : sandbox (dry-run)
disque : 70.9 % utilise

espace par dossier :
  logs : 0 Mo
  reports : 0 Mo
  releases : 0 Mo

doublons detectes (meme contenu, SHA-256) :
  doublon-b.txt, doublon-a.txt (0 Mo)

candidats a la suppression : 2 (0 Mo recuperables)
  reports/old-report.json (regle rapports, 120 j, 0 Mo)
  logs/app.log.1 (regle logs-anciens, 21 j, 0 Mo)
```

Le bac à sable contient aussi deux fichiers de même contenu à sa racine
(`doublon-a.txt`, `doublon-b.txt`), pour montrer la détection de doublons
par empreinte SHA-256 : purement informatif, jamais de suppression
automatique à partir de ce résultat.

Pour nettoyer réellement (toujours sur le bac à sable, jamais ailleurs) :

```powershell
python retain.py sandbox --policy config.example.json --apply --yes
```

Options principales : `--apply`, `--yes`, `--alert`, `--verbose`,
`--format text|json`, `--output <fichier>`. Le détail de chaque option est
dans `python retain.py --help`.

## Variables d'environnement

| Variable | Rôle |
|---|---|
| `RETAIN_WEBHOOK_URL` | URL du webhook (format Discord) utilisée par `--alert`. Jamais écrite dans un fichier du dépôt : `--alert` sans cette variable fait sortir l'outil en code 2. |

## Codes de sortie

| Code | Sens |
|---|---|
| 0 | Remplissage sous le seuil, et toutes les suppressions ont réussi (s'il y en avait) |
| 1 | Remplissage au moins égal au seuil configuré, ou au moins une suppression a échoué |
| 2 | Racine absente/interdite, politique invalide, ou `--alert` sans `RETAIN_WEBHOOK_URL` |

## Limites connues

- Les tailles (`size_mb`) sont arrondies à l'entier le plus proche : les
  fichiers du bac à sable de démonstration (quelques octets) s'affichent à
  0 Mo, ce qui est normal pour des données de test.
- Le remplissage du disque est mesuré une seule fois au début du run ; il
  n'est pas remesuré après une suppression dans le même run.
- Les dossiers symboliques ne sont pas gérés spécifiquement au-delà du
  comportement par défaut de `Path.walk()` (qui ne les suit pas) ; seuls les
  fichiers symboliques sont explicitement vérifiés.
- Pas d'implémentation des extensions `keep_last`, action `archive` et
  règle `"directories": true` du sujet. La détection de doublons est
  implémentée (voir ci-dessus) ; elle lit en entier (`read_bytes`) chaque
  fichier qui partage sa taille avec au moins un autre, pour calculer son
  empreinte SHA-256, ce qui convient aux tailles de ce projet mais ne
  serait pas adapté à d'énormes fichiers.
- Sous Windows, la création de lien symbolique (dans `make_tree.py`)
  demande le mode développeur ou les droits administrateur ; son
  comportement est vérifié par la pipeline CI, qui tourne sous Linux.

## Usage de l'IA

Nous avons utilisé **Claude (Anthropic)** pendant le projet, uniquement comme aide à
la rédaction et à la relecture de la documentation (`README.md` et
`docs/conception.md`). Aucun secret (token, URL de webhook, fichier `.env`) n'a
été collé dans l'outil.

### Pour quoi faire

- Proposer un plan et des formulations pour le `README.md` : installation,
  exemple de commande, variables d'environnement, codes de sortie, limites.
- Reformuler certaines phrases de `docs/conception.md` pour les rendre plus
  claires.
- Vérifier la cohérence entre le tableau des codes de sortie et le reste de la
  documentation.

### Ce que nous avons gardé, réécrit ou vérifié

- **Gardé** : quelques formulations générales et le plan de la documentation.
- **Réécrit / adapté** : tous les exemples de commandes et de sorties ont été
  vérifiés sur notre propre bac à sable généré par `make_tree.py`. Les limites
  documentées correspondent à notre code, pas à une réponse générique de l'IA.
- **Vérifié** : les choix techniques, le schéma des modules et le comportement
  réel de l'outil viennent de notre implémentation et de nos tests.

### Erreur de l'IA repérée

Claude avait proposé une formulation affirmant que `Path.match()` suffisait
pour interpréter les motifs contenant `**`. En vérifiant avec la documentation
Python et le sujet, nous avons corrigé : c'est `PurePath.full_match()` qui
comprend `**` comme « zéro ou plusieurs dossiers ». Nous avons corrigé la
documentation en conséquence.

## Qui a fait quoi

Projet réalisé en binôme. Répartition principale :

| Domaine | Tâches principales | Responsable |
|---|---|---|
| Moteur de rétention | Parcours `Path.walk()`, espace par dossier, gros fichiers, `shutil.disk_usage`, gestion des erreurs fichier par fichier (`PermissionError`, `FileNotFoundError`) | EKOUETH MASSOUMOU Yvadore Reine |
| Politique et candidats | Validation du JSON, priorité de `protected`, première règle `match`, `PurePath.full_match`, `older_than_days`, collecte des candidats | EKOUETH MASSOUMOU Yvadore Reine |
| Suppression sécurisée | Deux phases collecte puis suppression, simulation par défaut, `--apply`, confirmation `input`, `--yes`, journal `retain-actions.log`, garde-fous racines interdites et liens symboliques | EKOUETH MASSOUMOU Yvadore Reine |
| CLI et sorties | `argparse`, `--format text/json`, `--output`, `--verbose`, séparation rapport stdout / logs stderr, codes de sortie 0/1/2 |  CISSE Cheikh Ahmadou Bamba |
| Alerting et doublons | `--alert`, `RETAIN_WEBHOOK_URL`, `requests.post` avec timeout, détection de doublons SHA-256 purement informative | CISSE Cheikh Ahmadou Bamba |
| Bac à sable et CI | `make_tree.py --seed 7`, dates `os.utime`, fichier protégé, lien symbolique `logs/old.log`, `config.example.json`, `requirements.txt`, pipeline CI et artefacts JSON | CISSE Cheikh Ahmadou Bamba |
| Documentation | `README.md`, `docs/conception.md`, limites, section « Usage de l’IA », cohérence des exemples avec le code | les deux |
| Revue croisée | Relecture du code de l’autre, tests manuels sur le bac à sable, préparation de la démo et des questions de soutenance | Les deux |

Les deux membres ont participé aux tests sur le bac à sable généré et à la
préparation de la soutenance. Chacun sait expliquer l’ensemble du code, pas
seulement la partie qu’il a écrite.