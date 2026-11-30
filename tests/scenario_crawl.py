"""Lance un vrai crawl Scrapy sur un faux site (pages enregistrées), et affiche le résultat en JSON.

Exécuté dans un processus à part par test_telechargement.py : Scrapy installe sa boucle
d'événements pour tout le processus, ce qui gênerait les autres tests.
"""
import json
import sys
from pathlib import Path

import httpx2
from scrapy import signals
from scrapy.crawler import CrawlerProcess
from scrapy.utils.project import get_project_settings

from commun.config import Config
from mission2.spiders.annonces import AnnoncesSpider
from tests.test_client import TempsSimule

SITE = "http://127.0.0.1:8000"
DONNEES = Path(__file__).parent / "donnees"
LISTE_PARTENAIRES = '<html><head><meta name="wouri-controle" content="0123456789abcdef"></head><body>' \
                    '<ul class="partenaires"><li><a href="/partenaire/bouquinerie-nde">B</a></li></ul></body></html>'

demandes = []                                    # (chemin, User-Agent) reçus par le faux site


def faux_site(requete):
    chemin = requete.url.path
    demandes.append((requete.url.raw_path.decode(), requete.headers.get("User-Agent")))
    if chemin == "/robots.txt":
        return httpx2.Response(200, text=(DONNEES / "robots.txt").read_text(encoding="utf-8"))
    if chemin == "/annonces/":
        # La dernière page de la liste : 2 fiches, pas de page suivante.
        return httpx2.Response(200, html=(DONNEES / "liste_derniere.html").read_text(encoding="utf-8"))
    if chemin.startswith("/annonce/"):
        return httpx2.Response(200, html=(DONNEES / "fiche.html").read_text(encoding="utf-8"))
    if chemin == "/partenaires/":
        return httpx2.Response(200, html=LISTE_PARTENAIRES)
    if chemin.startswith("/partenaire/"):
        return httpx2.Response(200, html=(DONNEES / "partenaire.html").read_text(encoding="utf-8"))
    return httpx2.Response(404)


def main(base):
    temps = TempsSimule()
    reglages = get_project_settings()
    reglages.setdict({
        "VIGIE_CONFIG": Config(wouri_url=SITE, groupe="G07", mot_de_passe="x", courriel="vigie@exemple.com"),
        "VIGIE_BASE": base,
        "VIGIE_CLIENT_OPTIONS": {"transport": httpx2.MockTransport(faux_site),
                                 "horloge": temps.horloge, "dormir": temps.dormir},
        "LOG_LEVEL": "WARNING",
    }, priority="cmdline")
    elements = []
    processus = CrawlerProcess(reglages)
    crawler = processus.create_crawler(AnnoncesSpider)
    crawler.signals.connect(lambda item, **_: elements.append(item), signal=signals.item_scraped, weak=False)
    processus.crawl(crawler, site=SITE)
    processus.start()
    print(json.dumps({"elements": elements, "demandes": demandes}, ensure_ascii=False, default=str))


if __name__ == "__main__":
    main(sys.argv[1])
