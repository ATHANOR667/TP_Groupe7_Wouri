"""Enchaînement des étapes de la Vigie : collecte, captures, téléchargements, lecture des captures.

Chaque étape est le script de sa mission, lancé dans un processus séparé :
  - une étape qui échoue (code de sortie non nul, plantage, délai dépassé) est journalisée et n'interrompt
    pas les suivantes ; chacune travaille avec ce que la base contient déjà ;
  - la sortie complète de chaque étape est gardée dans donnees/journaux/<exécution>/<étape>.log ;
  - la table executions garde, pour chaque exécution, le statut, le code et la durée de chaque étape.
"""
import logging
import os
import subprocess
import sys
import time
from datetime import datetime
from enum import Enum

from commun.config import RACINE

journal = logging.getLogger("vigie.orchestre")

# (nom, description, script et arguments, délai maximal en secondes)
ETAPES = (
    ("collecte", "Collecte des annonces et des partenaires (mission 2)", ["mission2_collecte.py"], 3600),
    ("captures", "Captures des fiches et espace partenaire (mission 3)", ["mission3_captures.py"], 3 * 3600),
    ("images", "Téléchargement des images et Commons (mission 4)", ["mission4_images.py"], 2 * 3600),
    ("lecture", "Lecture des captures par l'OCR (mission 5)", ["mission5_lecture.py"], 3600),
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS executions (
    execution TEXT NOT NULL,              -- identifiant de l'exécution : date et heure de lancement
    etape TEXT NOT NULL,
    description TEXT,
    debut TEXT NOT NULL, fin TEXT NOT NULL, duree_s REAL NOT NULL,
    code INTEGER,                         -- code de sortie du script (NULL : délai dépassé ou lancement impossible)
    statut TEXT NOT NULL,                 -- reussie, echouee, expiree
    journal TEXT NOT NULL,                -- fichier qui contient toute la sortie de l'étape
    PRIMARY KEY (execution, etape)
)"""


class StatutEtape(str, Enum):
    REUSSIE = "reussie"
    ECHOUEE = "echouee"
    EXPIREE = "expiree"

    def label(self):
        return {"reussie": "Réussie", "echouee": "En échec", "expiree": "Délai dépassé"}[self.value]

    def color(self):
        """Variante de badge pour le rapport."""
        return {"reussie": "succes", "echouee": "danger", "expiree": "attention"}[self.value]


def commande(script_et_arguments):
    script, *arguments = script_et_arguments
    return [sys.executable, str(RACINE / script), *arguments]


def lancer_etape(connexion, execution, nom, description, commande_, delai, dossier):
    """Lance une étape, attend sa fin (ou le délai), l'enregistre. Ne lève jamais d'exception."""
    dossier.mkdir(parents=True, exist_ok=True)
    fichier_journal = dossier / f"{nom}.log"
    debut, chrono, code = datetime.now(), time.monotonic(), None
    journal.info("Étape %s : début", nom)
    with open(fichier_journal, "w", encoding="utf-8") as sortie:
        try:
            code = subprocess.run(commande_, cwd=RACINE, stdout=sortie, stderr=subprocess.STDOUT, timeout=delai,
                                  env={**os.environ, "PYTHONUNBUFFERED": "1"}).returncode
            statut = StatutEtape.REUSSIE if code == 0 else StatutEtape.ECHOUEE
        except subprocess.TimeoutExpired:
            statut = StatutEtape.EXPIREE
            sortie.write(f"\n[vigie] délai de {delai} s dépassé : étape arrêtée\n")
        except OSError as erreur:
            statut = StatutEtape.ECHOUEE
            sortie.write(f"\n[vigie] lancement impossible : {erreur}\n")
    duree = time.monotonic() - chrono
    connexion.execute(
        "INSERT OR REPLACE INTO executions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (execution, nom, description, debut.isoformat(timespec="seconds"),
         datetime.now().isoformat(timespec="seconds"), round(duree, 1), code, statut.value,
         str(fichier_journal.relative_to(RACINE) if fichier_journal.is_relative_to(RACINE) else fichier_journal)))
    connexion.commit()
    if statut is StatutEtape.REUSSIE:
        journal.info("Étape %s : réussie en %.0f s", nom, duree)
    else:
        journal.error("Étape %s : %s (code %s) après %.0f s, voir %s", nom, statut.label(), code, duree, fichier_journal)
    return statut


def executer(connexion, execution, etapes, dossier, avant=None):
    """Lance les étapes dans l'ordre, quoi qu'il arrive à chacune. Rend {nom: statut}.
    etapes : liste de (nom, description, commande, délai) ; avant(nom, description) est appelé avant chaque étape."""
    connexion.execute(SCHEMA)
    statuts = {}
    for nom, description, commande_, delai in etapes:
        if avant:
            avant(nom, description)
        statuts[nom] = lancer_etape(connexion, execution, nom, description, commande_, delai, dossier)
    return statuts


def fin_du_journal(chemin, lignes=15):
    """Dernières lignes d'un journal d'étape (le résumé du script, ou la cause d'un échec)."""
    chemin = chemin if os.path.isabs(chemin) else RACINE / chemin
    try:
        with open(chemin, encoding="utf-8", errors="replace") as fichier:
            return "".join(fichier.readlines()[-lignes:])
    except OSError:
        return ""
