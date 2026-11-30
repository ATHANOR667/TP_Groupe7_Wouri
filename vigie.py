"""La Vigie en une seule commande : collecte, captures, téléchargements, lecture des captures, rapport.

Usage :
    python vigie.py                               # toutes les étapes, puis le rapport
    python vigie.py --etapes lecture              # seulement certaines étapes (le rapport est toujours produit)
    python vigie.py --etapes                      # aucune étape : seulement le rapport

Une étape en échec est journalisée et n'interrompt pas les suivantes. Chaque exécution produit :
    donnees/journaux/<exécution>/<étape>.log et vigie.log   sortie complète de chaque étape, journal général
    donnees/rapports/rapport-<exécution>.html               rapport à ouvrir dans un navigateur
Une seconde exécution le même jour met à jour les lignes du jour, sans doublons.
Code de sortie 1 si une étape a échoué.

Lancement automatique chaque jour à 6 h (crontab -e) :
    0 6 * * * cd /chemin/vers/vigie_wouri && /chemin/vers/python vigie.py
"""
import argparse
import logging
import sys
from datetime import datetime

from commun.base import DONNEES, ouvrir_base
from commun.config import RACINE
from mission6 import orchestre, rapport

NOMS = [nom for nom, *_ in orchestre.ETAPES]


def principal(choisies):
    debut = datetime.now()
    execution = debut.strftime("%Y-%m-%d_%H-%M-%S")
    dossier = DONNEES / "journaux" / execution
    dossier.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s : %(message)s",
                        handlers=[logging.FileHandler(dossier / "vigie.log", encoding="utf-8"), logging.StreamHandler()])
    journal = logging.getLogger("vigie")

    etapes = [(nom, description, orchestre.commande(script), delai)
              for nom, description, script, delai in orchestre.ETAPES if nom in choisies]
    connexion = ouvrir_base()
    statuts = orchestre.executer(connexion, execution, etapes, dossier,
                                 avant=lambda nom, description: print(f"\n▶ {description}…", flush=True))

    try:
        chemin = rapport.generer(connexion, execution, debut.isoformat(timespec="seconds"))
        journal.info("Rapport : %s", chemin.relative_to(RACINE))
    except Exception:
        journal.exception("Rapport : échec de la génération")
        chemin = None
    connexion.close()

    print(f"\n=== Vigie : exécution du {execution}")
    for nom, statut in statuts.items():
        print(f"  {nom:<10} {statut.label()}")
    if chemin:
        print(f"  Rapport : {chemin.relative_to(RACINE)}")
    return 0 if chemin and all(s is orchestre.StatutEtape.REUSSIE for s in statuts.values()) else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Vigie Wouri : toutes les étapes puis le rapport")
    parser.add_argument("--etapes", nargs="*", choices=NOMS, default=NOMS,
                        help=f"étapes à lancer, dans l'ordre normal (par défaut : {' '.join(NOMS)})")
    sys.exit(principal(set(parser.parse_args().etapes)))
