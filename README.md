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
  implémentée (voir ci-dessus) ; elle lit chaque fichier en entier
  (`read_bytes`) pour calculer son empreinte SHA-256, ce qui convient aux
  tailles de ce projet mais ne serait pas adapté à d'énormes fichiers.
- Sous Windows, la création de lien symbolique (dans `make_tree.py`)
  demande le mode développeur ou les droits administrateur ; son
  comportement est vérifié par la pipeline CI, qui tourne sous Linux.
