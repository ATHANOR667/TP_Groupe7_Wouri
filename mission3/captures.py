"""Capture d'une fiche d'annonce telle que l'acheteur la voit.

Pour chaque fiche : ouvrir, faire défiler jusqu'en bas (la galerie charge ses photos quand elle
devient visible), attendre que toutes les images soient affichées et les polices prêtes,
puis capturer le bloc de l'annonce. L'empreinte SHA-256 prouve que la capture n'a pas changé depuis.
"""
import hashlib
import logging
from datetime import datetime
from urllib.parse import urljoin, urlsplit

from playwright.async_api import TimeoutError as DelaiDepasse

from commun.base import DONNEES
from commun.config import RACINE

BLOC_ANNONCE = "article.annonce"
ATTENTE_MAX_MS = 60_000                 # large : chaque image attend son tour (Crawl-delay d'1 s)
journal = logging.getLogger("vigie.captures")

SCHEMA = """
CREATE TABLE IF NOT EXISTS captures (
    annonce TEXT NOT NULL, jour TEXT NOT NULL,
    chemin TEXT NOT NULL,                 -- fichier PNG, relatif au dossier du projet
    sha256 TEXT NOT NULL,
    date TEXT NOT NULL,                   -- date et heure de la capture
    url TEXT NOT NULL,
    navigateur TEXT NOT NULL,             -- version, taille de fenêtre, facteur d'échelle
    complete INTEGER NOT NULL,            -- 0 si des photos n'ont pas fini de charger
    PRIMARY KEY (annonce, jour)
)"""

# Vrai quand la galerie a ajouté toutes ses photos et que chaque image du bloc a fini de charger
# (complete est vrai aussi pour une image en échec, par exemple bloquée par robots.txt).
RENDU_TERMINE = """(bloc) => {
  const article = document.querySelector(bloc);
  if (!article) return false;
  const suite = article.querySelector('.galerie-suite');
  if (suite && suite.querySelectorAll('img').length < Number(suite.dataset.nb || 0)) return false;
  return [...article.querySelectorAll('img')].every((i) => i.complete);
}"""

PHOTOS_DU_BLOC = """(bloc) => [...document.querySelectorAll(bloc + ' img')].map(
  (i) => ({src: i.getAttribute('src') || '', srcset: i.getAttribute('srcset') || ''}))"""


def largeurs(base, photo):
    """Adresses et largeurs d'une image : chaque taille du srcset, sinon le src seul (largeur inconnue)."""
    resultat = []
    for morceau in photo["srcset"].split(","):
        parties = morceau.split()
        if len(parties) == 2 and parties[1].endswith("w") and parties[1][:-1].isdigit():
            resultat.append((urljoin(base, parties[0]), int(parties[1][:-1])))
    if not resultat and photo["src"]:
        resultat.append((urljoin(base, photo["src"]), None))
    return resultat


async def capturer_fiche(page, annonce, url, jour, dossier=DONNEES / "captures"):
    """Ouvre la fiche, attend la fin du rendu, capture le bloc. Rend un dictionnaire décrivant la capture."""
    await page.goto(url, wait_until="load")
    # Défilement jusqu'en bas : c'est ce qui déclenche le chargement de la galerie.
    await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
    complete = True
    try:
        await page.wait_for_function(RENDU_TERMINE, arg=BLOC_ANNONCE, timeout=ATTENTE_MAX_MS, polling=250)
    except DelaiDepasse:
        complete = False
        journal.warning("%s : rendu incomplet après %d s, capture quand même", annonce, ATTENTE_MAX_MS // 1000)
    await page.evaluate("document.fonts.ready.then(() => true)")
    await page.evaluate("window.scrollTo(0, 0)")

    dossier = dossier / jour
    dossier.mkdir(parents=True, exist_ok=True)
    fichier = dossier / f"{annonce}.png"
    image = await page.locator(BLOC_ANNONCE).screenshot(path=fichier, animations="disabled", caret="hide")

    photos = []
    for photo in await page.evaluate(PHOTOS_DU_BLOC, BLOC_ANNONCE):
        photos.extend(largeurs(page.url, photo))
    return {
        "annonce": annonce, "jour": jour,
        "chemin": str(fichier.relative_to(RACINE)) if fichier.is_relative_to(RACINE) else str(fichier),
        "sha256": hashlib.sha256(image).hexdigest(),
        "date": datetime.now().isoformat(timespec="seconds"),
        "url": url, "complete": complete, "photos": photos,
    }


def enregistrer(connexion, capture, navigateur):
    """Table captures + photos découvertes au rendu (complètent la table photos de la mission 2)."""
    connexion.execute(
        "INSERT OR REPLACE INTO captures (annonce, jour, chemin, sha256, date, url, navigateur, complete) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (capture["annonce"], capture["jour"], capture["chemin"], capture["sha256"], capture["date"],
         capture["url"], navigateur, int(capture["complete"])))
    for url, largeur in capture["photos"]:
        if largeur is None:
            continue                                  # la table photos exige une largeur
        connexion.execute(
            "INSERT INTO photos (annonce, url, largeur, source, premier_jour, dernier_jour) "
            "VALUES (?, ?, ?, 'rendu', ?, ?) "
            "ON CONFLICT (annonce, url) DO UPDATE SET dernier_jour = excluded.dernier_jour",
            (capture["annonce"], url, largeur, capture["jour"], capture["jour"]))
    connexion.commit()


def enregistrer_jetons(connexion, jetons, jour):
    """Jetons trouvés dans les réponses JSON (API de la galerie, API du tableau de bord)."""
    for url, jeton in jetons:
        morceaux = urlsplit(url)
        chemin = morceaux.path + (f"?{morceaux.query}" if morceaux.query else "")
        connexion.execute("INSERT OR REPLACE INTO controles (chemin, jeton, jour, source) VALUES (?, ?, ?, 'api')",
                          (chemin, jeton, jour))
    connexion.commit()
