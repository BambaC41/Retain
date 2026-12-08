"""
Genere un bac a sable (sandbox) pour tester retain.py sans jamais toucher
a de vrais fichiers.

Usage :
    python make_tree.py sandbox --seed 7

Cree une arborescence avec :
- des logs anciens et recents, pour tester la regle "logs-anciens"
  (older_than_days: 14) ;
- des rapports anciens et recents, pour tester la regle "rapports"
  (older_than_days: 90) ;
- un fichier protege dans releases/, volontairement tres ancien : il doit
  survivre meme si son age depasse toutes les regles, car "protected" est
  toujours verifie avant les regles ;
- un lien symbolique logs/old.log qui pointe vers un fichier HORS du bac a
  sable (dossier frere "sandbox-outside") : son nom correspond a la regle
  "logs-anciens", mais retain.py ne doit jamais le suivre ni le supprimer ;
- deux fichiers de meme contenu a la racine du bac a sable, pour tester la
  detection de doublons (aucune regle ni dossier ne les cible, pour ne pas
  changer les candidats a la suppression deja documentes dans le README).

Le generateur est necessaire car git ne conserve pas les dates de
modification (mtime) : sans lui, impossible de tester la regle
"older_than_days" de maniere fiable et reproductible. Les ages generes
sont fixes (pas tires au hasard) ; --seed est conserve pour que la
commande corresponde a celle attendue par le sujet et la CI.
"""

import argparse
import os
import sys
import time
from pathlib import Path

UN_JOUR_EN_SECONDES = 24 * 60 * 60


def ecrire_fichier_date(chemin, contenu, age_jours):
    """Cree un fichier texte puis force sa date de modification (mtime) dans le passe."""
    chemin.parent.mkdir(parents=True, exist_ok=True)
    chemin.write_text(contenu, encoding="utf-8")

    date_modification = time.time() - age_jours * UN_JOUR_EN_SECONDES
    os.utime(chemin, (date_modification, date_modification))


def creer_lien_symbolique(lien, cible):
    """
    Cree un lien symbolique `lien` -> `cible`.

    Sous Windows, creer un lien symbolique demande soit les droits
    administrateur, soit le mode developpeur active dans les parametres.
    Si la creation echoue, on previent sur stderr sans arreter le script :
    le reste du bac a sable reste utilisable pour les autres tests.
    """
    lien.parent.mkdir(parents=True, exist_ok=True)
    try:
        if lien.exists() or lien.is_symlink():
            lien.unlink()
        lien.symlink_to(cible)
    except OSError as erreur:
        print(
            f"avertissement : impossible de creer le lien symbolique {lien} "
            f"({erreur}). Active le mode developpeur Windows ou lance le "
            f"script en administrateur pour tester ce cas precis.",
            file=sys.stderr,
        )


def main():
    parser = argparse.ArgumentParser(
        description="Genere un bac a sable pour tester retain.py."
    )
    parser.add_argument(
        "racine", help="dossier du bac a sable a creer (ex. sandbox)"
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=7,
        help="sans effet sur le contenu genere (fixe) ; conserve pour la commande attendue par le sujet et la CI",
    )
    args = parser.parse_args()

    racine = Path(args.racine)
    dossier_exterieur = racine.parent / "sandbox-outside"

    ecrire_fichier_date(
        racine / "logs" / "app.log.1", "ancien log applicatif\n", age_jours=21
    )
    ecrire_fichier_date(
        racine / "logs" / "app.log.2", "log applicatif recent\n", age_jours=2
    )

    ecrire_fichier_date(
        racine / "reports" / "old-report.json",
        '{"status": "ancien"}\n',
        age_jours=120,
    )
    ecrire_fichier_date(
        racine / "reports" / "recent-report.json",
        '{"status": "recent"}\n',
        age_jours=5,
    )

    ecrire_fichier_date(
        racine / "releases" / "v1.0" / "app.tar.gz",
        "version livree, ne jamais supprimer\n",
        age_jours=365,
    )

    cible = dossier_exterieur / "outside.log"
    ecrire_fichier_date(
        cible,
        "fichier hors du bac a sable : ne doit jamais disparaitre\n",
        age_jours=30,
    )
    creer_lien_symbolique(racine / "logs" / "old.log", cible.resolve())

    contenu_duplique = "fichier duplique pour tester la detection de doublons\n"
    ecrire_fichier_date(racine / "doublon-a.txt", contenu_duplique, age_jours=1)
    ecrire_fichier_date(racine / "doublon-b.txt", contenu_duplique, age_jours=1)

    print(f"bac a sable genere dans {racine} (seed={args.seed})")


if __name__ == "__main__":
    main()
