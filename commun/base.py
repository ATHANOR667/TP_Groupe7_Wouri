"""Base SQLite de la Vigie : un seul fichier, partagé par toutes les missions."""
import sqlite3
from pathlib import Path

from commun.config import RACINE

DONNEES = RACINE / "donnees"                 # hors Git (.gitignore)
BASE = DONNEES / "vigie.sqlite"


def ouvrir_base(chemin=BASE):
    """Ouvre la base (et crée le dossier donnees/ au besoin). ":memory:" donne une base de test."""
    if str(chemin) != ":memory:":
        Path(chemin).parent.mkdir(parents=True, exist_ok=True)
    return sqlite3.connect(chemin)
