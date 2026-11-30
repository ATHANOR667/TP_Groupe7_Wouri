"""Enregistre quelques vraies pages du site dans tests/donnees/, pour tester la mission 2 sans le site.

Usage :
    python mission2_pages_modeles.py

5 requêtes au plus (robots.txt compris), toutes par le client poli de la mission 1 :
première et dernière page de la liste, la première fiche de la liste et sa page partenaire.
"""
import asyncio
import re
import sys

from parsel import Selector

from commun.base import ouvrir_base
from commun.client import ClientVigie
from commun.config import RACINE, charger_config
from commun.journal import JournalRequetes

DOSSIER = RACINE / "tests" / "donnees"


async def telecharger(client, url, nom):
    reponse = await client.get(url)
    reponse.raise_for_status()
    (DOSSIER / nom).write_text(reponse.text, encoding="utf-8")
    print(f"  {nom:<22} ← {url}")
    return Selector(text=reponse.text)


async def principal():
    config = charger_config()
    site = config.wouri_url
    DOSSIER.mkdir(parents=True, exist_ok=True)
    connexion = ouvrir_base()
    async with ClientVigie(config, journal=JournalRequetes(connexion)) as client:
        liste = await telecharger(client, f"{site}/annonces/", "liste_page1.html")

        total = re.search(r"page \d+ sur (\d+)", liste.css("p.resultats::text").get(""))
        if total and total.group(1) != "1":
            await telecharger(client, f"{site}/annonces/?page={total.group(1)}", "liste_derniere.html")

        fiche_url = site + liste.css("li.carte h2 a::attr(href)").get()
        fiche = await telecharger(client, fiche_url, "fiche.html")

        partenaire_url = site + fiche.css("p.vendeur a::attr(href)").get()
        await telecharger(client, partenaire_url, "partenaire.html")
    connexion.close()
    print(f"\nPages enregistrées dans {DOSSIER.relative_to(RACINE)}/")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(principal()))
