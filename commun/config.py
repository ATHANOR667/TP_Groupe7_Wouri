"""Configuration de la Vigie : lecture du .env et construction des deux User-Agents.

Tout ce qui dépend du groupe (code, mot de passe, courriel) vient du fichier .env.
À la soutenance, le code de groupe change : on modifie le .env, jamais le code.
"""
import re
from dataclasses import dataclass
from pathlib import Path

import httpx2
from dotenv import dotenv_values

RACINE = Path(__file__).resolve().parent.parent      # dossier vigie_wouri/
NOM_OUTIL = "VigieWouri"
VERSION = "1.0"

OBLIGATOIRES = ("WOURI_URL", "WOURI_GROUPE", "WOURI_MOT_DE_PASSE", "COURRIEL")
RE_GROUPE = re.compile(r"[A-Za-z0-9-]{2,12}")        # format reconnu par le site dans le User-Agent
RE_COURRIEL = re.compile(r"[^@\s;()]+@[^@\s;()]+\.[^@\s;()]+")


class ConfigurationInvalide(Exception):
    """Le .env est absent, incomplet ou contient une valeur au mauvais format."""


@dataclass(frozen=True)
class Config:
    wouri_url: str
    groupe: str
    mot_de_passe: str
    courriel: str

    @property
    def ua_wouri(self):
        """Format imposé par le sujet : VigieWouri/1.0 (+CODE_GROUPE; courriel)."""
        return f"{NOM_OUTIL}/{VERSION} (+{self.groupe}; {self.courriel})"

    @property
    def ua_commons(self):
        """Politique Wikimedia : nom/version (contact) bibliothèque/version."""
        return f"{NOM_OUTIL}/{VERSION} (contact: {self.courriel}) httpx2/{httpx2.__version__}"


def charger_config(fichier=RACINE / ".env"):
    """Lit le .env (et seulement lui : une variable restée dans le terminal ne peut pas s'y substituer)."""
    fichier = Path(fichier)
    if not fichier.exists():
        raise ConfigurationInvalide(f"{fichier} introuvable : copier .env.example en .env et le remplir")
    valeurs = {cle: (valeur or "").strip() for cle, valeur in dotenv_values(fichier).items()}

    manquantes = [cle for cle in OBLIGATOIRES if not valeurs.get(cle)]
    if manquantes:
        raise ConfigurationInvalide(f"variables manquantes dans {fichier.name} : {', '.join(manquantes)}")

    groupe = valeurs["WOURI_GROUPE"].upper()           # le site met lui aussi le code en majuscules
    if not RE_GROUPE.fullmatch(groupe):
        raise ConfigurationInvalide(f"WOURI_GROUPE={groupe!r} : 2 à 12 caractères (lettres, chiffres, tiret)")
    if not RE_COURRIEL.fullmatch(valeurs["COURRIEL"]):
        raise ConfigurationInvalide("COURRIEL : il faut une adresse réelle (Wikimedia l'exige)")

    return Config(
        wouri_url=valeurs["WOURI_URL"].rstrip("/"),
        groupe=groupe,
        mot_de_passe=valeurs["WOURI_MOT_DE_PASSE"],
        courriel=valeurs["COURRIEL"],
    )
