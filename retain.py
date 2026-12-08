"""
retain : scanne une arborescence, applique une politique de retention JSON
et journalise chaque suppression. Simulation par defaut : rien n'est modifie
sans --apply, et --apply demande une confirmation sauf avec --yes.

Usage :
    python retain.py <racine> --policy <politique.json> [options]
"""

import argparse
import hashlib
import json
import logging
import os
import shutil
import sys
import time
from datetime import datetime
from pathlib import Path

import requests

log = logging.getLogger(__name__)

RACINES_INTERDITES = [Path("/"), Path("/home"), Path("/usr"), Path("/etc"), Path("C:/")]

UN_JOUR_EN_SECONDES = 24 * 60 * 60
UN_MO_EN_OCTETS = 1024 * 1024
NOM_JOURNAL_ACTIONS = "retain-actions.log"


def analyser_arguments():
    """Declare et lit les arguments de la ligne de commande."""
    parser = argparse.ArgumentParser(
        description=(
            "Scanne une arborescence, applique une politique de retention "
            "et journalise chaque suppression. Simulation par defaut, "
            "rien n'est jamais supprime sans --apply."
        )
    )
    parser.add_argument(
        "racine",
        help="dossier a analyser (ex. sandbox)",
    )
    parser.add_argument(
        "--policy",
        required=True,
        help="chemin du fichier JSON decrivant la politique de retention",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="execute reellement les suppressions (sans elle, rien n'est modifie)",
    )
    parser.add_argument(
        "--yes",
        action="store_true",
        help="confirme --apply sans demander de taper 'oui' (usage cron)",
    )
    parser.add_argument(
        "--alert",
        action="store_true",
        help="envoie une alerte webhook si le remplissage du disque depasse le seuil",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="affiche les logs de niveau DEBUG en plus de INFO",
    )
    parser.add_argument(
        "--format",
        choices=["text", "json"],
        default="text",
        help="format du rapport : text ou json (defaut : text)",
    )
    parser.add_argument(
        "--output",
        help="fichier ou ecrire le rapport (defaut : stdout)",
    )
    return parser.parse_args()


def configurer_logging(verbose):
    """
    Configure le logging sur stderr (jamais sur stdout, reserve au rapport).

    Niveau INFO par defaut, DEBUG si --verbose est passe.
    """
    niveau = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=niveau,
        format="%(levelname)s: %(message)s",
        stream=sys.stderr,
    )


def check_root(root):
    """
    Verifie que la racine a analyser est utilisable et sans danger.

    Sort avec le code 2 (erreur d'argument, cf. cahier des charges) si :
    - la racine n'existe pas ;
    - ce n'est pas un dossier ;
    - c'est une racine interdite (/, /home, /usr, /etc, C:\\ ou le dossier
      personnel de l'utilisateur).

    On compare les chemins apres resolve() : cela normalise les chemins
    relatifs (. et ..) et les liens, pour qu'un chemin detourne ne passe pas
    la verification.
    """
    chemin = root.resolve()

    if not chemin.exists():
        log.error("racine introuvable : %s", root)
        sys.exit(2)

    if not chemin.is_dir():
        log.error("racine invalide, ce n'est pas un dossier : %s", root)
        sys.exit(2)

    interdictions = RACINES_INTERDITES + [Path.home()]
    for interdite in interdictions:
        if chemin == interdite.resolve():
            log.error("racine interdite : %s", root)
            sys.exit(2)


def load_policy(path):
    """
    Charge et valide la politique de retention.

    Sort en code 2 si le fichier est illisible ou mal forme, si une regle
    n'a pas de champ 'match' (politique invalide, cf. cahier des charges),
    ou si older_than_days / disk_alert_percent ne sont pas des nombres (ils
    servent ensuite dans des comparaisons numeriques).
    Les champs optionnels manquants sont lus avec .get(cle, defaut) la ou ils
    servent, avec les valeurs par defaut de l'exemple du sujet.
    """
    try:
        with open(path, encoding="utf-8") as f:
            policy = json.load(f)
    except (OSError, json.JSONDecodeError) as e:
        log.error("politique illisible (%s) : %s", path, e)
        sys.exit(2)

    for regle in policy.get("rules", []):
        if "match" not in regle:
            log.error("politique invalide : une regle n'a pas de champ 'match'")
            sys.exit(2)
        if "older_than_days" in regle and not isinstance(regle["older_than_days"], (int, float)):
            log.error("politique invalide : older_than_days doit etre un nombre")
            sys.exit(2)

    if "disk_alert_percent" in policy and not isinstance(policy["disk_alert_percent"], (int, float)):
        log.error("politique invalide : disk_alert_percent doit etre un nombre")
        sys.exit(2)

    return policy


def est_protege(chemin_relatif, motifs_proteges):
    """Vrai si le chemin correspond a au moins un motif protege (prioritaire sur tout)."""
    return any(chemin_relatif.full_match(motif) for motif in motifs_proteges)


def regle_correspondante(chemin_relatif, regles):
    """Renvoie la premiere regle dont le motif correspond, ou None si aucune ne correspond."""
    for regle in regles:
        if chemin_relatif.full_match(regle["match"]):
            return regle
    return None


def scanner(root, policy):
    """
    Parcourt l'arborescence sous root et construit les informations brutes :
    espace par dossier de premier niveau, gros fichiers, candidats a la
    suppression, erreurs rencontrees.

    Deux phases obligatoires (cf. sujet) : cette fonction ne fait que
    collecter. La suppression effective est faite ensuite par
    supprimer_candidats, une fois la liste complete connue.
    """
    usage_par_dossier = {}
    gros_fichiers = []
    candidats = []
    erreurs = []
    fichiers_par_taille = {}

    proteges = policy.get("protected", [])
    regles = policy.get("rules", [])
    big_file_mb = policy.get("big_file_mb", 500)
    top_n = policy.get("top_n", 20)

    maintenant = time.time()
    seuil_gros_fichier_octets = big_file_mb * UN_MO_EN_OCTETS

    for dossier, _sous_dossiers, fichiers in root.walk():
        for nom_fichier in fichiers:
            chemin = dossier / nom_fichier
            chemin_relatif = chemin.relative_to(root)

            if chemin.is_symlink():
                continue

            try:
                info = chemin.stat()
            except OSError as e:
                log.warning("fichier illisible : %s (%s)", chemin_relatif.as_posix(), e)
                erreurs.append({"path": chemin_relatif.as_posix(), "error": type(e).__name__})
                continue

            taille_octets = info.st_size

            fichiers_par_taille[taille_octets] = fichiers_par_taille.get(taille_octets, []) + [
                {"path": chemin_relatif.as_posix(), "chemin_absolu": chemin}
            ]

            if len(chemin_relatif.parts) > 1:
                dossier_niveau_1 = chemin_relatif.parts[0]
                usage_par_dossier[dossier_niveau_1] = (
                    usage_par_dossier.get(dossier_niveau_1, 0) + taille_octets
                )

            if taille_octets > seuil_gros_fichier_octets:
                gros_fichiers.append(
                    {
                        "path": chemin_relatif.as_posix(),
                        "size_mb": round(taille_octets / UN_MO_EN_OCTETS),
                    }
                )

            if est_protege(chemin_relatif, proteges):
                continue

            regle = regle_correspondante(chemin_relatif, regles)
            if regle is None:
                continue

            age_jours = (maintenant - info.st_mtime) / UN_JOUR_EN_SECONDES
            if age_jours > regle.get("older_than_days", 0):
                candidats.append(
                    {
                        "path": chemin_relatif.as_posix(),
                        "rule": regle.get("name", regle["match"]),
                        "size_mb": round(taille_octets / UN_MO_EN_OCTETS),
                        "age_days": int(age_jours),
                        "chemin_absolu": chemin,
                    }
                )

    gros_fichiers.sort(key=lambda f: f["size_mb"], reverse=True)
    gros_fichiers = gros_fichiers[:top_n]

    usage_liste = [
        {"path": nom, "size_mb": round(taille / UN_MO_EN_OCTETS)}
        for nom, taille in sorted(usage_par_dossier.items(), key=lambda kv: kv[1], reverse=True)
    ]

    doublons = detecter_doublons(fichiers_par_taille, erreurs)

    return {
        "usage_by_dir": usage_liste,
        "big_files": gros_fichiers,
        "candidates": candidats,
        "duplicates": doublons,
        "errors": erreurs,
    }


def detecter_doublons(fichiers_par_taille, erreurs):
    """
    Regroupe les fichiers de meme taille, puis par empreinte SHA-256, pour
    signaler les doublons dans le rapport.

    Uniquement informatif : aucune suppression n'est jamais decidee a
    partir de ce resultat. Un fichier illisible au moment du hachage est
    logue et ajoute a erreurs, sans arreter la detection pour les autres.
    """
    doublons = []

    for taille, fichiers in fichiers_par_taille.items():
        if len(fichiers) < 2:
            continue

        par_empreinte = {}
        for fichier in fichiers:
            try:
                contenu = fichier["chemin_absolu"].read_bytes()
            except OSError as e:
                log.warning("fichier illisible : %s (%s)", fichier["path"], e)
                erreurs.append({"path": fichier["path"], "error": type(e).__name__})
                continue

            empreinte = hashlib.sha256(contenu).hexdigest()
            par_empreinte[empreinte] = par_empreinte.get(empreinte, []) + [fichier["path"]]

        for empreinte, chemins in par_empreinte.items():
            if len(chemins) > 1:
                doublons.append(
                    {
                        "sha256": empreinte,
                        "size_mb": round(taille / UN_MO_EN_OCTETS),
                        "paths": chemins,
                    }
                )

    return doublons


def mesurer_disque(root):
    """Mesure le remplissage du disque qui porte la racine."""
    total, utilise, _libre = shutil.disk_usage(root)
    return {
        "total_gb": round(total / 1024**3, 1),
        "used_gb": round(utilise / 1024**3, 1),
        "used_percent": round(utilise / total * 100, 1),
    }


def demander_confirmation(nombre, espace_mb):
    """Demande a l'utilisateur de taper 'oui' avant de supprimer quoi que ce soit."""
    reponse = input(
        f"{nombre} fichier(s) candidat(s), {espace_mb} Mo a liberer. "
        f"Taper 'oui' pour confirmer la suppression : "
    )
    return reponse.strip().lower() == "oui"


def supprimer_candidats(candidats, journal_path):
    """
    Supprime chaque candidat et note l'action dans retain-actions.log.

    Si un fichier a disparu entre le scan et la suppression (ou en cas de
    permission refusee), l'erreur est capturee fichier par fichier : on ne
    s'arrete pas au premier echec, et il est ajoute a la liste des erreurs.
    """
    appliques = []
    erreurs = []
    horodatage = datetime.now().astimezone().isoformat(timespec="seconds")

    with open(journal_path, "a", encoding="utf-8") as journal:
        for candidat in candidats:
            chemin_absolu = candidat["chemin_absolu"]
            try:
                chemin_absolu.unlink()
                appliques.append({"path": candidat["path"], "result": "supprime"})
                resultat_journal = "supprime"
            except OSError as e:
                erreurs.append({"path": candidat["path"], "error": type(e).__name__})
                resultat_journal = f"echec ({type(e).__name__})"

            journal.write(
                f"{horodatage} {resultat_journal} {candidat['path']} "
                f"(regle {candidat['rule']})\n"
            )

    return appliques, erreurs


def envoyer_alerte(disque, seuil):
    """
    Envoie une alerte webhook (format Discord) quand le seuil est depasse.

    L'URL vient uniquement de la variable d'environnement RETAIN_WEBHOOK_URL
    (jamais en dur dans le code ni dans le depot : aucun secret commite).
    Le message d'une exception requests contient l'URL appelee, donc le
    secret : en cas d'echec, on logue seulement type(e).__name__, jamais e.
    """
    url = os.environ["RETAIN_WEBHOOK_URL"]
    message = {
        "content": (
            f"retain : disque a {disque['used_percent']} % "
            f"(seuil {seuil} % depasse)"
        )
    }
    try:
        reponse = requests.post(url, json=message, timeout=5)
        reponse.raise_for_status()
    except requests.RequestException as e:
        log.warning("echec de l'envoi de l'alerte : %s", type(e).__name__)


def construire_rapport(
    racine_affichee,
    mode,
    disque,
    alerte,
    scan,
    appliques,
    erreurs_suppression,
    exit_code,
):
    """Assemble le rapport final, au format exact decrit dans le cahier des charges."""
    candidats_sans_chemin_absolu = [
        {
            "path": c["path"],
            "rule": c["rule"],
            "size_mb": c["size_mb"],
            "age_days": c["age_days"],
        }
        for c in scan["candidates"]
    ]
    reclaimable_mb = sum(c["size_mb"] for c in scan["candidates"])

    return {
        "tool": "retain",
        "root": racine_affichee,
        "mode": mode,
        "disk": {**disque, "alert": alerte},
        "usage_by_dir": scan["usage_by_dir"],
        "big_files": scan["big_files"],
        "duplicates": scan["duplicates"],
        "candidates": candidats_sans_chemin_absolu,
        "reclaimable_mb": reclaimable_mb,
        "applied": appliques,
        "errors": scan["errors"] + erreurs_suppression,
        "exit_code": exit_code,
    }


def formater_texte(rapport):
    """Rendu lisible du rapport pour un humain (format --format text, par defaut)."""
    lignes = [
        f"retain - racine : {rapport['root']} ({rapport['mode']})",
        f"disque : {rapport['disk']['used_percent']} % utilise"
        + (" -- SEUIL DEPASSE" if rapport["disk"]["alert"] else ""),
        "",
        "espace par dossier :",
    ]
    for d in rapport["usage_by_dir"]:
        lignes.append(f"  {d['path']} : {d['size_mb']} Mo")

    if rapport["big_files"]:
        lignes.append("")
        lignes.append("gros fichiers :")
        for f in rapport["big_files"]:
            lignes.append(f"  {f['path']} : {f['size_mb']} Mo")

    if rapport["duplicates"]:
        lignes.append("")
        lignes.append("doublons detectes (meme contenu, SHA-256) :")
        for d in rapport["duplicates"]:
            lignes.append(f"  {', '.join(d['paths'])} ({d['size_mb']} Mo)")

    lignes.append("")
    lignes.append(
        f"candidats a la suppression : {len(rapport['candidates'])} "
        f"({rapport['reclaimable_mb']} Mo recuperables)"
    )
    for c in rapport["candidates"]:
        lignes.append(
            f"  {c['path']} (regle {c['rule']}, {c['age_days']} j, {c['size_mb']} Mo)"
        )

    if rapport["applied"]:
        lignes.append("")
        lignes.append(f"supprimes : {len(rapport['applied'])}")
        for a in rapport["applied"]:
            lignes.append(f"  {a['path']} : {a['result']}")

    if rapport["errors"]:
        lignes.append("")
        lignes.append(f"erreurs : {len(rapport['errors'])}")
        for e in rapport["errors"]:
            lignes.append(f"  {e['path']} : {e['error']}")

    return "\n".join(lignes)


def ecrire_rapport(rapport, format_rapport, output):
    """
    Ecrit le rapport sur stdout, ou dans --output si fourni. Jamais de print
    pour les logs.

    Sort en code 2 si --output est injoignable (dossier inexistant, droits
    refuses), comme les autres arguments invalides.
    """
    if format_rapport == "json":
        texte = json.dumps(rapport, indent=2, ensure_ascii=False)
    else:
        texte = formater_texte(rapport)

    if output:
        try:
            Path(output).write_text(texte + "\n", encoding="utf-8")
        except OSError as e:
            log.error("rapport injoignable (%s) : %s", output, e)
            sys.exit(2)
    else:
        print(texte)


def main():
    args = analyser_arguments()
    configurer_logging(args.verbose)

    racine = Path(args.racine)
    check_root(racine)
    log.info("racine OK")

    policy = load_policy(args.policy)

    if args.alert and "RETAIN_WEBHOOK_URL" not in os.environ:
        log.error("--alert demande mais RETAIN_WEBHOOK_URL n'est pas definie")
        sys.exit(2)

    racine_resolue = racine.resolve()
    disque = mesurer_disque(racine_resolue)
    scan = scanner(racine_resolue, policy)

    mode = "apply" if args.apply else "dry-run"
    appliques = []
    erreurs_suppression = []

    if args.apply and scan["candidates"]:
        nombre = len(scan["candidates"])
        espace_mb = sum(c["size_mb"] for c in scan["candidates"])
        if args.yes or demander_confirmation(nombre, espace_mb):
            appliques, erreurs_suppression = supprimer_candidats(
                scan["candidates"], Path(NOM_JOURNAL_ACTIONS)
            )
            log.info("%d fichier(s) supprime(s)", len(appliques))
        else:
            log.info("suppression annulee par l'utilisateur")

    seuil = policy.get("disk_alert_percent", 85)
    alerte = disque["used_percent"] >= seuil
    exit_code = 1 if (alerte or erreurs_suppression) else 0

    rapport = construire_rapport(
        args.racine, mode, disque, alerte, scan, appliques, erreurs_suppression, exit_code
    )
    ecrire_rapport(rapport, args.format, args.output)

    if args.alert and alerte:
        envoyer_alerte(disque, seuil)

    sys.exit(exit_code)


if __name__ == "__main__":
    main()
