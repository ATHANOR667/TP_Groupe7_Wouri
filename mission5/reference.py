"""Échantillon de référence : prix relevés À LA MAIN par le groupe, pour noter honnêtement l'OCR.

1. preparer() choisit 30 annonces : 15 où l'OCR a vu un bandeau, 15 sans (tirage au hasard, graine fixe),
   puis les mélange. Le fichier est créé avec la colonne prix_affiche vide : c'est le groupe qui la remplit
   en regardant les captures. Un fichier existant n'est jamais écrasé.
2. taux() : part des annonces de l'échantillon dont le prix lu par l'OCR = le prix relevé à la main.
3. matrice() : la Vigie a-t-elle bien signalé les annonces vraiment suspectes ?
   vraie réponse = prix relevé à la main ≠ prix saisi ; réponse de la Vigie = motif « prix » dans verifications.
"""
import csv
import random
from pathlib import Path

from commun.config import RACINE

FICHIER = RACINE / "mission5" / "reference.csv"
CHAMPS = ["annonce", "capture", "prix_affiche", "bandeau", "releve_le"]
TAILLE = 30
GRAINE = 2026

SCHEMA = """
CREATE TABLE IF NOT EXISTS evaluations_ocr (
    jour TEXT NOT NULL, pretraitement TEXT NOT NULL,
    bons INTEGER NOT NULL, total INTEGER NOT NULL, taux REAL NOT NULL,
    secondes_par_capture REAL NOT NULL,
    retenu INTEGER NOT NULL,              -- 1 pour le prétraitement utilisé par la Vigie (meilleur taux)
    PRIMARY KEY (jour, pretraitement)
)"""


def choisir(lectures, taille=TAILLE, graine=GRAINE):
    """lectures : {annonce: Lecture}. Moitié avec bandeau vu par l'OCR, moitié sans, puis mélange."""
    tirage = random.Random(graine)
    avec = sorted(a for a, l in lectures.items() if l.bandeau)
    sans = sorted(a for a, l in lectures.items() if not l.bandeau)
    n_avec = min(len(avec), taille // 2)
    choix = tirage.sample(avec, n_avec) + tirage.sample(sans, min(len(sans), taille - n_avec))
    tirage.shuffle(choix)
    return choix


def preparer(lectures, captures, chemin=FICHIER):
    """Crée le fichier à remplir. Rend False (sans rien toucher) s'il existe déjà."""
    if chemin.exists():
        return False
    with open(chemin, "w", newline="", encoding="utf-8") as fichier:
        ecrivain = csv.DictWriter(fichier, fieldnames=CHAMPS)
        ecrivain.writeheader()
        for annonce in choisir(lectures):
            ecrivain.writerow({"annonce": annonce, "capture": captures[annonce], "prix_affiche": "",
                               "bandeau": "", "releve_le": ""})
    return True


def charger(chemin=FICHIER):
    """Lignes déjà remplies : {annonce: {"prix_affiche": int, "bandeau": bool|None, "capture": str}}."""
    if not Path(chemin).exists():
        return {}
    releves = {}
    with open(chemin, newline="", encoding="utf-8") as fichier:
        for ligne in csv.DictReader(fichier):
            prix = (ligne.get("prix_affiche") or "").replace(" ", "").replace(" ", "")
            if prix:
                bandeau = (ligne.get("bandeau") or "").strip().lower()
                releves[ligne["annonce"]] = {"prix_affiche": int(prix), "capture": ligne["capture"],
                                             "bandeau": {"oui": True, "non": False}.get(bandeau)}
    return releves


def taux(releves, prix_lus):
    """prix_lus : {annonce: prix lu ou None}. Rend (bons, total, [(annonce, relevé, lu) des erreurs])."""
    erreurs = [(a, r["prix_affiche"], prix_lus.get(a)) for a, r in sorted(releves.items())
               if prix_lus.get(a) != r["prix_affiche"]]
    return len(releves) - len(erreurs), len(releves), erreurs


def matrice(releves, saisis, signales):
    """saisis : {annonce: prix saisi} ; signales : annonces que la Vigie signale pour leur prix.
    Rend vrais/faux positifs/négatifs, précision et rappel."""
    m = {"vp": 0, "fp": 0, "fn": 0, "vn": 0}
    for annonce, releve in releves.items():
        vraiment_suspecte = releve["prix_affiche"] != saisis.get(annonce)
        signalee = annonce in signales
        m[("v" if vraiment_suspecte == signalee else "f") + ("p" if signalee else "n")] += 1
    m["precision"] = m["vp"] / (m["vp"] + m["fp"]) if m["vp"] + m["fp"] else None
    m["rappel"] = m["vp"] / (m["vp"] + m["fn"]) if m["vp"] + m["fn"] else None
    return m
