"""Modèles Pydantic : ce qu'une annonce et un partenaire doivent respecter pour entrer en base.

Une donnée qui ne respecte pas le modèle est rejetée (et journalisée par le pipeline),
au lieu d'entrer en base et de fausser la comparaison des prix en mission 5.

Les règles sont celles du métier (un ISBN a une clé de contrôle, un prix est positif…),
pas celles d'un groupe en particulier : elles doivent tenir avec un autre code de groupe.
"""
import re
from datetime import date
from enum import Enum

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, field_validator


class Etat(str, Enum):
    NEUF = "neuf"
    BON_ETAT = "bon état"
    USE = "usé"

    def label(self):
        return {"neuf": "Neuf", "bon état": "Bon état", "usé": "Usé"}[self.value]

    def color(self):
        """Variante de badge pour le rapport."""
        return {"neuf": "succes", "bon état": "info", "usé": "attention"}[self.value]


def cle_isbn_valide(chiffres):
    """Vérifie la clé de contrôle d'un ISBN-13 (ou ISBN-10, terminé éventuellement par X)."""
    if len(chiffres) == 13 and chiffres.isdigit():
        return sum(int(c) * (1 if i % 2 == 0 else 3) for i, c in enumerate(chiffres)) % 10 == 0
    if len(chiffres) == 10 and chiffres[:9].isdigit() and (chiffres[9].isdigit() or chiffres[9] == "X"):
        valeurs = [int(c) for c in chiffres[:9]] + [10 if chiffres[9] == "X" else int(chiffres[9])]
        return sum(v * (10 - i) for i, v in enumerate(valeurs)) % 11 == 0
    return False


def entier_depuis_texte(valeur):
    """'12 000 FCFA' (espaces fines insécables comprises) -> 12000 ; un nombre est rendu tel quel."""
    if isinstance(valeur, str):
        chiffres = re.sub(r"\D", "", valeur)
        return int(chiffres) if chiffres else valeur
    return valeur


class Modele(BaseModel):
    # strip des espaces autour des textes ; champ inconnu = erreur (une faute de frappe dans le spider se voit)
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")


class Annonce(Modele):
    id: str = Field(pattern=r"^[A-Za-z0-9_-]+$")             # « Référence » de la fiche
    url: HttpUrl
    titre: str = Field(min_length=1)
    auteur: str | None = None
    isbn: str
    prix: int = Field(gt=0)                                   # prix SAISI, en FCFA
    etat: Etat
    partenaire: str = Field(min_length=1)                     # slug de la page du partenaire
    partenaire_nom: str = Field(min_length=1)
    ville: str = Field(min_length=1)
    publiee: date
    description: str = ""

    @field_validator("isbn", mode="before")
    @classmethod
    def isbn_valide(cls, valeur):
        chiffres = re.sub(r"[\s-]", "", str(valeur)).upper()
        if not cle_isbn_valide(chiffres):
            raise ValueError(f"ISBN invalide (clé de contrôle) : {valeur!r}")
        return chiffres

    @field_validator("prix", mode="before")
    @classmethod
    def prix_en_entier(cls, valeur):
        return entier_depuis_texte(valeur)

    @field_validator("etat", mode="before")
    @classmethod
    def etat_normalise(cls, valeur):
        return valeur.strip().lower() if isinstance(valeur, str) else valeur


class Partenaire(Modele):
    id: str = Field(pattern=r"^[A-Za-z0-9_-]+$")
    slug: str = Field(min_length=1)
    nom: str = Field(min_length=1)
    ville: str = Field(min_length=1)
    quartier: str | None = None
    depuis: date | None = None
    description: str = ""
    nb_annonces: int = Field(ge=0)

    @field_validator("nb_annonces", mode="before")
    @classmethod
    def nb_en_entier(cls, valeur):
        return entier_depuis_texte(valeur)


class Photo(Modele):
    annonce: str = Field(min_length=1)
    url: HttpUrl
    largeur: int = Field(gt=0)


class PhotoVille(Modele):
    partenaire: str = Field(min_length=1)
    url: HttpUrl
    largeur: int = Field(gt=0)


class Controle(Modele):
    chemin: str = Field(pattern=r"^/")
    jeton: str = Field(pattern=r"^[0-9A-Za-z]{8,64}$")
    jour: date
    source: str = Field(min_length=1)          # html (mission 2), rendu (mission 3), image (mission 4)…


# Type d'élément produit par le spider -> modèle qui le valide.
MODELES = {"annonce": Annonce, "partenaire": Partenaire, "photo": Photo,
           "photo_ville": PhotoVille, "controle": Controle}
