"""Comparaison du prix lu sur la capture (ce que voit l'acheteur) au prix saisi (ce que lit la modération).

Table verifications : une ligne par annonce et par jour (une seconde exécution le même jour la remplace).
  statut  conforme  : prix lu = prix saisi, et aucune photo copiée ;
          suspect   : prix lu différent du prix saisi, et/ou photo presque identique à celle d'une autre annonce ;
          illisible : l'OCR n'a pas pu lire le prix (et aucune photo copiée) : un humain doit regarder la capture.
  motif   prix, photo ou prix+photo (vide si conforme).
"""
from enum import Enum

SCHEMA = """
CREATE TABLE IF NOT EXISTS verifications (
    annonce TEXT NOT NULL, jour TEXT NOT NULL,
    prix_saisi INTEGER,                   -- collecté en mission 2 (HTML / JSON-LD)
    prix_lu INTEGER,                      -- lu par l'OCR sur la capture : bandeau s'il existe, sinon ligne « Prix »
    ecart INTEGER,                        -- prix_lu - prix_saisi (négatif : l'acheteur voit moins cher)
    statut TEXT NOT NULL,                 -- conforme, suspect, illisible
    motif TEXT,                           -- prix, photo, prix+photo
    bandeau INTEGER NOT NULL,             -- 1 si un bandeau promotionnel a été vu
    prix_page INTEGER,                    -- prix de la ligne « Prix : … » lu sur la capture
    confiance REAL,                       -- confiance de Tesseract sur le prix retenu (0-100)
    photo_proche TEXT,                    -- annonces dont une photo est presque identique
    capture TEXT, pretraitement TEXT,
    PRIMARY KEY (annonce, jour)
)"""


class Statut(str, Enum):
    CONFORME = "conforme"
    SUSPECT = "suspect"
    ILLISIBLE = "illisible"

    def label(self):
        return {"conforme": "Conforme", "suspect": "Suspecte", "illisible": "Prix illisible"}[self.value]

    def color(self):
        """Variante de badge pour le rapport."""
        return {"conforme": "succes", "suspect": "danger", "illisible": "attention"}[self.value]


def juger(prix_saisi, prix_lu, photo_proche=False):
    """Rend (statut, motif)."""
    motifs = []
    if prix_lu is not None and prix_saisi is not None and prix_lu != prix_saisi:
        motifs.append("prix")
    if photo_proche:
        motifs.append("photo")
    if motifs:
        return Statut.SUSPECT, "+".join(motifs)
    if prix_lu is None or prix_saisi is None:
        return Statut.ILLISIBLE, None
    return Statut.CONFORME, None


def enregistrer(connexion, jour, annonce, prix_saisi, lecture, capture, pretraitement, proches=()):
    statut, motif = juger(prix_saisi, lecture.prix_lu, bool(proches))
    ecart = lecture.prix_lu - prix_saisi if lecture.prix_lu is not None and prix_saisi is not None else None
    connexion.execute(
        "INSERT OR REPLACE INTO verifications (annonce, jour, prix_saisi, prix_lu, ecart, statut, motif, bandeau, "
        "prix_page, confiance, photo_proche, capture, pretraitement) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (annonce, jour, prix_saisi, lecture.prix_lu, ecart, statut.value, motif, int(lecture.bandeau),
         lecture.prix_page, lecture.confiance, ", ".join(sorted(proches)) or None, str(capture), pretraitement))
    return statut
