"""Un crawl Scrapy complet passe bien par le client de la mission 1 (option B)."""
import json
import sqlite3
import subprocess
import sys
from collections import Counter
from pathlib import Path

import pytest

RACINE = Path(__file__).parent.parent


@pytest.fixture(scope="module")
def crawl(tmp_path_factory):
    base = tmp_path_factory.mktemp("crawl") / "vigie.sqlite"
    sortie = subprocess.run([sys.executable, "-m", "tests.scenario_crawl", str(base)], cwd=RACINE,
                            capture_output=True, text=True, timeout=120)
    assert sortie.returncode == 0, sortie.stderr[-2000:]
    resultat = json.loads(sortie.stdout.strip().splitlines()[-1])
    connexion = sqlite3.connect(base)
    resultat["requetes"] = connexion.execute("SELECT source, url, statut FROM requetes ORDER BY rowid").fetchall()
    connexion.close()
    return resultat


def test_le_robots_txt_est_la_premiere_requete(crawl):
    assert crawl["demandes"][0][0] == "/robots.txt"
    assert [chemin for chemin, _ in crawl["demandes"]].count("/robots.txt") == 1


def test_toutes_les_requetes_portent_le_user_agent_vigie(crawl):
    assert {ua for _, ua in crawl["demandes"]} == {"VigieWouri/1.0 (+G07; vigie@exemple.com)"}


def test_chaque_requete_est_dans_la_table_requetes(crawl):
    assert len(crawl["requetes"]) == len(crawl["demandes"])
    assert all(source == "wouri" and statut == 200 for source, _, statut in crawl["requetes"])


def test_le_crawl_produit_les_elements_attendus(crawl):
    types = Counter(e["type"] for e in crawl["elements"])
    # Faux site : 1 page de liste (2 fiches), la liste des partenaires et 1 page partenaire.
    assert types["annonce"] == 2
    assert types["partenaire"] == 1                         # visité une seule fois malgré 3 liens
    assert types["photo"] == 6 and types["photo_ville"] == 6
    assert types["controle"] == 5                           # liste, 2 fiches, liste partenaires, partenaire


def test_adresse_interdite_ignoree_par_scrapy_et_jamais_demandee():
    import asyncio
    from types import SimpleNamespace

    import httpx2
    from scrapy import Request
    from scrapy.exceptions import IgnoreRequest
    from scrapy.settings import Settings

    from mission2.telechargement import GestionnaireVigie
    from tests.test_client import CONFIG, FauxServeur, SITE, TempsSimule

    temps = TempsSimule()
    serveur = FauxServeur(temps)
    crawler = SimpleNamespace(settings=Settings({
        "VIGIE_CONFIG": CONFIG, "VIGIE_BASE": ":memory:",
        "VIGIE_CLIENT_OPTIONS": {"transport": httpx2.MockTransport(serveur),
                                 "horloge": temps.horloge, "dormir": temps.dormir}}))

    async def scenario():
        gestionnaire = GestionnaireVigie(crawler)
        try:
            with pytest.raises(IgnoreRequest):
                await gestionnaire.download_request(Request(SITE + "/images/originaux/p1.jpg"))
            reponse = await gestionnaire.download_request(Request(SITE + "/annonces/"))
            assert reponse.status == 200 and reponse.text == "ok"
        finally:
            await gestionnaire.close()

    asyncio.run(scenario())
    assert serveur.chemins() == ["/robots.txt", "/annonces/"]
