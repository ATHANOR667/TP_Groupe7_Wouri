"""Mission 4 : téléchargement des photos des annonces et des miniatures libres de Commons.

Usage :
    python mission4_images.py                  # photos des annonces + Commons
    python mission4_images.py --limite 5       # essai : 5 photos d'annonces seulement
    python mission4_images.py --sans-commons   # photos des annonces seulement
    python mission4_images.py --commons-par-ville 0   # toutes les miniatures Commons retenues (par défaut : 20 par ville)

Une seule taille par photo d'annonce (la plus grande) : les tailles d'une même photo ont le même
contenu et les mêmes métadonnées. Une seconde exécution le même jour reçoit des 304 (rien n'est retéléchargé).
Code de sortie 1 si des téléchargements ont échoué (ils seront retentés à la prochaine exécution).
"""
import argparse
import asyncio
import logging
import re
import sys
import time
from collections import Counter
from datetime import date
from urllib.parse import urlsplit

from commun.base import DONNEES, ouvrir_base
from commun.client import ClientVigie
from commun.config import ConfigurationInvalide, charger_config
from commun.journal import JournalRequetes
from mission2.pipelines import SCHEMA as SCHEMA_MISSION2
from mission4 import commons
from mission4.telechargeur import SCHEMA as SCHEMA_IMAGES, Telechargeur

RE_TAILLE = re.compile(r"-\d+(\.\w+)$")          # /images/a/p4bda-1200.jpg -> /images/a/p4bda.jpg
RE_JETON = re.compile(r"controle=([0-9A-Za-z]+)")


def photos_a_telecharger(connexion, limite=0):
    """Pour chaque photo encore en ligne, la plus grande taille connue."""
    plus_grande = {}
    for annonce, url, largeur in connexion.execute(
            "SELECT annonce, url, largeur FROM photos WHERE dernier_jour = (SELECT MAX(dernier_jour) FROM photos)"):
        cle = (annonce, RE_TAILLE.sub(r"\1", url))
        if cle not in plus_grande or largeur > plus_grande[cle][1]:
            plus_grande[cle] = (url, largeur)
    images = [{"url": url, "source": "wouri", "annonce": annonce,
               "chemin": DONNEES / "images" / "annonces" / annonce / urlsplit(url).path.rsplit("/", 1)[-1]}
              for (annonce, _), (url, _) in sorted(plus_grande.items())]
    return images[:limite] if limite else images


def miniatures_commons(fiches, par_ville):
    """Miniatures à télécharger : au plus `par_ville` images retenues par ville (0 = toutes), sans doublon
    (un fichier peut être rangé dans plusieurs catégories)."""
    vues, images, compte = set(), [], Counter()
    for f in fiches:
        if not f["retenue"] or f["miniature"] in vues or (par_ville and compte[f["ville"]] >= par_ville):
            continue
        vues.add(f["miniature"])
        compte[f["ville"]] += 1
        nom = re.sub(r"[^\w.-]+", "_", f["titre"].split(":", 1)[-1])
        images.append({"url": f["miniature"], "source": "commons", "annonce": None, "largeur_max": commons.LARGEUR_MAX,
                       "chemin": DONNEES / "images" / "commons" / f["ville"] / nom})
    return images


def taille(octets):
    return f"{octets / 1e6:.1f} Mo" if octets >= 1e6 else f"{octets / 1e3:.0f} Ko"


def enregistrer_jetons(connexion, resultats, jour):
    """Le site cache un jeton de contrôle dans la description EXIF de ses images."""
    n = 0
    for r in resultats:
        if r["source"] != "wouri":
            continue
        trouve = RE_JETON.search(r.get("description") or "")
        if trouve:
            connexion.execute("INSERT OR REPLACE INTO controles (chemin, jeton, jour, source) VALUES (?, ?, ?, 'image')",
                              (urlsplit(r["url"]).path, trouve.group(1), jour))
            n += 1
    connexion.commit()
    return n


def resume(connexion, resultats, jour, duree, jetons, fiches, paquets):
    print(f"\n=== Mission 4 : {jour} ({duree:.0f} s)")
    for source in ("wouri", "commons"):
        urls = {r["url"] for r in resultats if r["source"] == source}
        if not urls:
            continue
        statuts = Counter(r["statut"] for r in resultats if r["url"] in urls)
        octets = sum(r["octets"] for r in resultats if r["url"] in urls)
        economise = connexion.execute(
            f"SELECT COALESCE(SUM(octets), 0) FROM images WHERE statut = 'inchangee' AND dernier_jour = ? "
            f"AND url IN ({','.join('?' * len(urls))})", (jour, *urls)).fetchone()[0]
        print(f"  {source:<8} {len(urls)} images : " + ", ".join(f"{n} {s}" for s, n in sorted(statuts.items())))
        print(f"           {taille(octets)} téléchargés, {taille(economise)} économisés grâce aux 304")
    gps = connexion.execute("SELECT COUNT(*) FROM images WHERE source = 'wouri' AND latitude IS NOT NULL").fetchone()[0]
    print(f"  Photos d'annonces avec une position GPS : {gps}")
    print(f"  Jetons trouvés dans l'EXIF            : {jetons}")
    if fiches is not None:
        retenues = sum(f["retenue"] for f in fiches)
        print(f"  Commons : {len(fiches)} fichiers dans les 3 catégories ({paquets} paquets d'API), {retenues} retenus")
        for raison, n in Counter(f["raison"] for f in fiches if not f["retenue"]).most_common(3):
            print(f"           non retenus : {n} × {raison}")


async def principal(limite, sans_commons, par_ville=20):
    try:
        config = charger_config()
    except ConfigurationInvalide as erreur:
        print(f"Configuration : {erreur}")
        return 1
    jour = date.today().isoformat()
    connexion = ouvrir_base()
    connexion.executescript(SCHEMA_MISSION2)
    connexion.execute(SCHEMA_IMAGES)
    images = photos_a_telecharger(connexion, limite)
    if not images:
        print("Aucune photo en base : lancer d'abord mission2_collecte.py et mission3_captures.py")
        return 1

    debut = time.monotonic()
    fiches = paquets = None
    async with ClientVigie(config, journal=JournalRequetes(connexion)) as client:
        if not sans_commons:
            try:
                fiches, paquets = await commons.explorer(client, connexion, jour)
                images += miniatures_commons(fiches, par_ville)
            except Exception as erreur:
                logging.getLogger("vigie.commons").error("API Commons : %s", erreur)
        print(f"{len(images)} images à vérifier ou télécharger…", flush=True)
        resultats = await Telechargeur(client, connexion, jour).tout_telecharger(images)

    jetons = enregistrer_jetons(connexion, resultats, jour)
    resume(connexion, resultats, jour, time.monotonic() - debut, jetons, fiches, paquets)
    erreurs = sum(r["statut"] == "erreur" for r in resultats)
    connexion.close()
    return 1 if erreurs or (not sans_commons and fiches is None) else 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s : %(message)s")
    parser = argparse.ArgumentParser(description="Mission 4 : téléchargement des images")
    parser.add_argument("--limite", type=int, default=0, help="ne prendre que N photos d'annonces")
    parser.add_argument("--sans-commons", action="store_true", help="ne pas interroger Wikimedia Commons")
    parser.add_argument("--commons-par-ville", type=int, default=20,
                        help="miniatures Commons téléchargées par ville (0 = toutes les images retenues)")
    arguments = parser.parse_args()
    sys.exit(asyncio.run(principal(arguments.limite, arguments.sans_commons, arguments.commons_par_ville)))
