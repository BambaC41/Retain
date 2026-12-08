# Conception de retain

## Schéma des modules et du flux de données

`retain.py` est un seul fichier, organisé en groupes de fonctions qui se
passent le relais dans `main()` :

```
                         +------------------+
 politique.json -------->|   load_policy    |
                         +------------------+
                                  |
 racine (argv) --+------>+---------------+
                  |       |  check_root   |---> sys.exit(2) si interdite
                  |       +---------------+
                  |
                  +------>+---------------+     +--------------------+
                          |    scanner    |---->| usage_by_dir       |
                          | (Path.walk)   |     | big_files          |
                          +---------------+     | candidates (+ chemin|
                                  |              |   absolu, interne)  |
                                  |              | errors              |
                                  |              +--------------------+
                                  v
                 (si --apply) +------------------+        retain-actions.log
                               | supprimer_       |  ---->  (journal, mode "a")
                               | candidats         |
                               +------------------+
                                  |
                                  v
                         +------------------+
                         | construire_rapport|
                         +------------------+
                                  |
                      +-----------+-----------+
                      v                       v
                 stdout / --output      (si --alert et seuil
                 (texte ou JSON)         dépassé) envoyer_alerte
                                              |
                                              v
                                   RETAIN_WEBHOOK_URL (env)
```

Entrées : la racine à scanner (argument positionnel), la politique JSON
(`--policy`), et la variable d'environnement `RETAIN_WEBHOOK_URL` si
`--alert` est demandé. Sorties : le rapport (stdout ou `--output`), le
journal des suppressions (`retain-actions.log`, un fichier qui s'accumule
d'un run à l'autre), les logs techniques (stderr, jamais mêlés au rapport),
et l'alerte webhook optionnelle.

## Format de la politique (config.example.json)

```json
{
  "protected": ["**/.git/**", "**/*.keep", "releases/**"],
  "rules": [
    { "name": "logs-anciens", "match": "logs/**/*.log*", "older_than_days": 14 },
    { "name": "rapports", "match": "reports/*.json", "older_than_days": 90 }
  ],
  "big_file_mb": 500,
  "top_n": 20,
  "disk_alert_percent": 85
}
```

`protected` est une liste de motifs toujours prioritaires sur les règles.
Chaque règle de `rules` a un `match` obligatoire (motif testé par
`PurePath.full_match`, où `**` veut dire « zéro ou plusieurs dossiers »),
un `name` et un `older_than_days` facultatifs (lus avec `.get()` et une
valeur par défaut au moment de l'utilisation, pas de modification de la
politique chargée). `big_file_mb`, `top_n` et `disk_alert_percent` sont
également facultatifs, avec les valeurs par défaut montrées ci-dessus.

## Format du rapport

```json
{
  "tool": "retain",
  "root": "sandbox",
  "mode": "dry-run",
  "disk": { "total_gb": 100.0, "used_gb": 42.8, "used_percent": 42.8, "alert": false },
  "usage_by_dir": [ { "path": "logs", "size_mb": 0 } ],
  "big_files": [],
  "duplicates": [ { "sha256": "e3e4...a11b", "size_mb": 0, "paths": ["doublon-a.txt", "doublon-b.txt"] } ],
  "candidates": [ { "path": "logs/app.log.1", "rule": "logs-anciens", "size_mb": 0, "age_days": 21 } ],
  "reclaimable_mb": 0,
  "applied": [],
  "errors": [],
  "exit_code": 0
}
```

`mode` vaut `"dry-run"` ou `"apply"` selon la présence de `--apply` (pas
selon qu'une suppression a réellement eu lieu). `applied` et `errors` ne
sont renseignés qu'après une suppression effective ; `errors` cumule aussi
les fichiers illisibles rencontrés pendant le scan, sans que ceux-ci
changent `exit_code`.

## Deux choix techniques justifiés

**1. Collecter tous les candidats avant d'en supprimer le moindre, en deux
passes distinctes.** `scanner()` ne fait que construire la liste des
candidats (avec leur chemin absolu gardé en interne) ; `supprimer_candidats()`
est appelée séparément, seulement si `--apply` est demandé et après
confirmation. L'alternative la plus simple — supprimer un fichier dès qu'il
est repéré pendant le parcours — a été écartée : le sujet exige d'afficher
le nombre de fichiers et l'espace concerné *avant* de demander la
confirmation, ce qui est impossible si la suppression se fait au fil de
l'eau. Séparer les deux passes garantit aussi que la simulation
(`dry-run`) montre exactement ce que `--apply` ferait, puisque c'est
littéralement la même collecte qui est utilisée dans les deux cas.

**2. Ne jamais loguer l'exception levée par un appel réseau échoué, mais
seulement son type.** La première version de `envoyer_alerte()` loguait
`logging.warning("webhook injoignable : %s", e)`. Or le message d'une
exception `requests` (`ConnectionError`, `Timeout`, `HTTPError`...) contient
l'URL complète qui a été appelée — donc, pour un webhook, le secret
lui-même. Une alerte échouée aurait ainsi pu écrire le secret dans les logs,
potentiellement visibles en CI. Le code logue désormais uniquement
`type(e).__name__` (ex. `ConnectionError`), suffisant pour comprendre la
nature de l'échec sans jamais risquer de divulguer l'URL.

## Limites connues

- Pas d'implémentation des extensions du sujet par ordre de priorité
  (`keep_last`, action `archive`, règle `"directories": true` avec
  `shutil.rmtree`). La détection de doublons, elle, est implémentée (voir
  la puce dédiée plus bas).
- Le remplissage du disque est mesuré une seule fois, en début de run ; il
  n'est pas remesuré après les suppressions dans le même run.
- `size_mb` est arrondi à l'entier le plus proche : sur des fichiers de
  test de quelques octets, cela affiche 0 Mo (comportement attendu, pas un
  bug, pour des données de démonstration volontairement minuscules).
- Les dossiers qui sont eux-mêmes des liens symboliques ne sont pas gérés
  au-delà du comportement par défaut de `Path.walk()` (qui ne les suit pas
  mais ne les exclut pas non plus activement) ; seuls les fichiers
  symboliques sont explicitement détectés et ignorés.
- Le test du comportement du lien symbolique n'a pas pu être vérifié
  manuellement sous Windows (mode développeur non activé sur le poste de
  développement) ; il est vérifié par la pipeline CI, qui tourne sous
  Linux où les liens symboliques se créent sans droits particuliers.
- La détection de doublons (`detecter_doublons`) regroupe d'abord les
  fichiers par taille, pour ne lire et hacher (SHA-256) que les fichiers
  qui partagent déjà une taille avec au moins un autre. Chaque fichier
  concerné est néanmoins lu en entier en mémoire (`read_bytes`) : adapté
  aux données de ce projet, mais pas à d'énormes fichiers.
