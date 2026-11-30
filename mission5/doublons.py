"""Photos presque identiques entre deux annonces différentes, d'après l'empreinte perceptuelle (dHash, mission 4).

On compare toutes les photos deux à deux (325 photos : environ 52 000 paires, moins d'une seconde).
Seuil choisi sur les vraies distances : jusqu'à 5 bits, les paires sont la même photo (copie exacte ou
retouchée) ; à partir de 7 bits, ce sont des couvertures différentes ; aucune paire à 6.
"""
from collections import defaultdict
from itertools import combinations

from mission4.empreintes import distance

SEUIL = 5

SCHEMA = """
CREATE TABLE IF NOT EXISTS photos_proches (
    jour TEXT NOT NULL,
    annonce_a TEXT NOT NULL, url_a TEXT NOT NULL,
    annonce_b TEXT NOT NULL, url_b TEXT NOT NULL,
    distance INTEGER NOT NULL,            -- bits différents entre les deux empreintes (0 = identiques)
    identiques INTEGER NOT NULL,          -- 1 si même SHA-256 : copie exacte du fichier
    PRIMARY KEY (jour, url_a, url_b)
)"""


def paires_proches(photos, seuil=SEUIL):
    """photos : liste de (annonce, url, dhash, sha256). Rend les paires d'annonces différentes sous le seuil."""
    paires = []
    for a, b in combinations(sorted(photos), 2):
        if a[0] == b[0] or not a[2] or not b[2]:
            continue
        d = distance(a[2], b[2])
        if d <= seuil:
            paires.append({"annonce_a": a[0], "url_a": a[1], "annonce_b": b[0], "url_b": b[1],
                           "distance": d, "identiques": a[3] is not None and a[3] == b[3]})
    return paires


def chercher(connexion, jour, annonces):
    """Compare les photos téléchargées des annonces données ; enregistre et rend {annonce: {autres annonces}}."""
    connexion.execute(SCHEMA)
    photos = [p for p in connexion.execute(
        "SELECT annonce, url, dhash, sha256 FROM images WHERE source = 'wouri' AND dhash IS NOT NULL "
        "AND statut IN ('telechargee', 'inchangee')") if p[0] in annonces]
    paires = paires_proches(photos)
    connexion.execute("DELETE FROM photos_proches WHERE jour = ?", (jour,))
    proches = defaultdict(set)
    for p in paires:
        connexion.execute("INSERT INTO photos_proches VALUES (?, ?, ?, ?, ?, ?, ?)",
                          (jour, p["annonce_a"], p["url_a"], p["annonce_b"], p["url_b"], p["distance"],
                           int(p["identiques"])))
        proches[p["annonce_a"]].add(p["annonce_b"])
        proches[p["annonce_b"]].add(p["annonce_a"])
    connexion.commit()
    return proches, paires
