"""Mission 5 : lecture des captures par l'OCR, comparaison au prix saisi, photos copiées, évaluation.

Usage :
    python mission5_lecture.py                         # lecture complète (voir ci-dessous)
    python mission5_lecture.py --preparer-reference    # crée mission5/reference.csv (30 annonces, prix à relever à la main)
    python mission5_lecture.py --pretraitement brut    # impose un prétraitement

Déroulement :
  1. si reference.csv est rempli : les 4 prétraitements sont essayés sur l'échantillon, le meilleur taux est retenu ;
  2. OCR de toutes les captures du dernier jour avec ce prétraitement ;
  3. photos presque identiques entre annonces (empreintes de la mission 4) ;
  4. table verifications : conforme / suspect / illisible ;
  5. si reference.csv est rempli : taux de prix bien lus et matrice de confusion.
Tout se passe sur la machine : aucune requête vers le site. Une seconde exécution le même jour remplace les lignes.
"""
import argparse
import os
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date

from commun.base import ouvrir_base
from commun.config import RACINE
from mission5 import doublons, reference, verification
from mission5.ocr import PRETRAITEMENTS, lire

PAR_DEFAUT = "recadrage"         # tant que l'échantillon de référence n'est pas rempli


def lire_tout(captures, pretraitement):
    """{annonce: chemin} -> ({annonce: Lecture}, secondes par capture). Plusieurs Tesseract en parallèle."""
    debut = time.monotonic()
    with ThreadPoolExecutor(max(1, min(4, os.cpu_count() or 1))) as executeur:
        lectures = dict(zip(captures, executeur.map(lambda a: lire(RACINE / captures[a], pretraitement), captures)))
    return lectures, (time.monotonic() - debut) / max(1, len(captures))


def comparer_pretraitements(connexion, jour, captures, releves):
    """Volet IA : taux de prix bien lus de chaque prétraitement sur l'échantillon ; rend le meilleur."""
    echantillon = {a: captures[a] for a in releves if a in captures}
    print(f"\nPrétraitements essayés sur l'échantillon de référence ({len(echantillon)} annonces) :")
    print(f"  {'prétraitement':<16}{'bien lus':>10}{'taux':>8}{'s/capture':>11}")
    resultats = []
    for nom in PRETRAITEMENTS:
        lectures, duree = lire_tout(echantillon, nom)
        bons, total, _ = reference.taux(releves, {a: l.prix_lu for a, l in lectures.items()})
        resultats.append((nom, bons, total, duree))
        print(f"  {nom:<16}{bons:>5} / {total:<3}{bons / total:>8.0%}{duree:>10.2f}")
    meilleur = max(resultats, key=lambda r: (r[1], -r[3]))[0]     # meilleur taux ; à égalité, le plus rapide
    connexion.execute(reference.SCHEMA)
    for nom, bons, total, duree in resultats:
        connexion.execute("INSERT OR REPLACE INTO evaluations_ocr VALUES (?, ?, ?, ?, ?, ?, ?)",
                          (jour, nom, bons, total, bons / total, round(duree, 3), int(nom == meilleur)))
    connexion.commit()
    print(f"  -> retenu : {meilleur}")
    return meilleur


def principal(preparer, impose):
    connexion = ouvrir_base()
    jour_captures = connexion.execute("SELECT MAX(jour) FROM captures").fetchone()[0]
    if not jour_captures:
        print("Aucune capture en base : lancer d'abord mission3_captures.py")
        return 1
    captures = dict(connexion.execute(
        "SELECT annonce, chemin FROM captures WHERE jour = ? AND complete = 1 ORDER BY annonce", (jour_captures,)))
    saisis = dict(connexion.execute(
        "SELECT id, prix FROM annonces WHERE jour = (SELECT MAX(jour) FROM annonces)"))
    jour = date.today().isoformat()

    if preparer:
        if reference.FICHIER.exists():
            print(f"{reference.FICHIER.relative_to(RACINE)} existe déjà : il n'est pas écrasé.")
            return 1
        print(f"Repérage des bandeaux sur {len(captures)} captures…", flush=True)
        lectures, _ = lire_tout(captures, PAR_DEFAUT)
        reference.preparer(lectures, captures)
        print(f"{reference.FICHIER.relative_to(RACINE)} créé : {reference.TAILLE} annonces, prix à relever à la main.")
        return 0

    releves = reference.charger()
    if impose:
        pretraitement = impose
    elif releves:
        pretraitement = comparer_pretraitements(connexion, jour, captures, releves)
    else:
        pretraitement = PAR_DEFAUT
        print(f"Échantillon de référence non rempli : prétraitement provisoire « {pretraitement} ».")

    print(f"\nLecture de {len(captures)} captures ({pretraitement})…", flush=True)
    lectures, duree = lire_tout(captures, pretraitement)
    proches, paires = doublons.chercher(connexion, jour, set(captures))
    connexion.execute(verification.SCHEMA)
    statuts = Counter()
    for annonce, lecture in lectures.items():
        statuts[verification.enregistrer(connexion, jour, annonce, saisis.get(annonce), lecture,
                                         captures[annonce], pretraitement, proches.get(annonce, ()))] += 1
    connexion.commit()

    print(f"\n=== Mission 5 : {jour} (captures du {jour_captures}, {duree:.2f} s par capture)")
    for statut in verification.Statut:
        print(f"  {statut.label():<16}: {statuts[statut]}")
    print(f"  Bandeaux vus    : {sum(l.bandeau for l in lectures.values())}")
    print("\n  Annonces signalées pour leur prix (prix saisi -> prix vu par l'acheteur) :")
    for annonce, saisi, lu, ecart in connexion.execute(
            "SELECT annonce, prix_saisi, prix_lu, ecart FROM verifications WHERE jour = ? AND motif LIKE '%prix%' "
            "ORDER BY annonce", (jour,)):
        print(f"    {annonce}  {saisi:>6} -> {lu:>6} FCFA  (écart {ecart:+})")
    print(f"\n  Photos presque identiques entre annonces (seuil {doublons.SEUIL} bits) : {len(paires)} paires")
    for p in sorted(paires, key=lambda p: (p["distance"], p["annonce_a"])):
        nature = "copie exacte" if p["identiques"] else "copie retouchée"
        print(f"    {p['annonce_a']} / {p['annonce_b']}  distance {p['distance']:>2}  ({nature})")
    illisibles = [a for a, l in lectures.items() if l.prix_lu is None]
    if illisibles:
        print(f"\n  À regarder à la main (prix illisible) : {', '.join(illisibles)}")

    if releves:
        bons, total, erreurs = reference.taux(releves, {a: l.prix_lu for a, l in lectures.items()})
        print(f"\n  Échantillon de référence : {bons} / {total} prix bien lus ({bons / total:.0%})")
        for annonce, releve, lu in erreurs:
            print(f"    {annonce} : relevé {releve}, lu {lu}")
        signales = {a for a, l in lectures.items()
                    if l.prix_lu is not None and saisis.get(a) is not None and l.prix_lu != saisis[a]}
        m = reference.matrice(releves, saisis, signales)
        pourcent = lambda v: "—" if v is None else f"{v:.0%}"
        print("  Matrice de confusion (annonce suspecte pour son prix) :")
        print("                         signalée   non signalée")
        print(f"    vraiment suspecte    {m['vp']:>8}   {m['fn']:>12}")
        print(f"    vraiment conforme    {m['fp']:>8}   {m['vn']:>12}")
        print(f"    précision {pourcent(m['precision'])}, rappel {pourcent(m['rappel'])}")
    else:
        print(f"\n  Taux de prix bien lus : remplir d'abord {reference.FICHIER.relative_to(RACINE)}")
    connexion.close()
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Mission 5 : lecture des captures")
    parser.add_argument("--preparer-reference", action="store_true", help="créer reference.csv (prix à relever)")
    parser.add_argument("--pretraitement", choices=list(PRETRAITEMENTS), help="imposer un prétraitement")
    arguments = parser.parse_args()
    sys.exit(principal(arguments.preparer_reference, arguments.pretraitement))
