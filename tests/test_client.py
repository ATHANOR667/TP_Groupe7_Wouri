"""Tests du client, sans le site ni Internet.

- httpx2.MockTransport remplace le réseau : un faux serveur répond, et on note chaque adresse demandée.
- TempsSimule remplace l'horloge : attendre 7 s prend 0 s, mais l'horloge avance bien de 7 s.
"""
import asyncio
from pathlib import Path

import httpx2
import pytest

from commun.client import ClientVigie, SourceInconnue
from commun.config import Config
from commun.robots import AdresseInterdite

SITE = "http://127.0.0.1:8000"
API_COMMONS = "https://commons.wikimedia.org/w/api.php"
ROBOTS = (Path(__file__).parent / "donnees" / "robots.txt").read_text(encoding="utf-8")
CONFIG = Config(wouri_url=SITE, groupe="G07", mot_de_passe="x", courriel="vigie@exemple.com")


class TempsSimule:
    def __init__(self):
        self.maintenant = 1000.0

    def horloge(self):
        return self.maintenant

    async def dormir(self, secondes):
        self.maintenant += secondes
        await asyncio.sleep(0)


class FauxServeur:
    """Répond aux requêtes et garde la liste (instant, méthode, adresse, User-Agent)."""

    def __init__(self, temps, reponses=None):
        self.temps = temps
        self.reponses = reponses or {}          # chemin -> liste de réponses successives
        self.demandes = []

    def __call__(self, requete):
        self.demandes.append((self.temps.horloge(), requete.method, requete.url.path,
                              requete.headers["User-Agent"]))
        if requete.url.path == "/robots.txt":
            return httpx2.Response(200, text=ROBOTS)
        file = self.reponses.get(requete.url.path)
        return file.pop(0) if file else httpx2.Response(200, text="ok")

    def chemins(self):
        return [chemin for _, _, chemin, _ in self.demandes]


def lancer(scenario, reponses=None):
    temps = TempsSimule()
    serveur = FauxServeur(temps, reponses)

    async def principal():
        async with ClientVigie(CONFIG, transport=httpx2.MockTransport(serveur),
                               horloge=temps.horloge, dormir=temps.dormir) as client:
            await scenario(client)

    asyncio.run(principal())
    return serveur


# ------------------------------------------------------------------ robots.txt
def test_adresse_interdite_jamais_demandee():
    async def scenario(client):
        with pytest.raises(AdresseInterdite):
            await client.get(SITE + "/recherche?q=senghor")
        with pytest.raises(AdresseInterdite):
            await client.get(SITE + "/images/originaux/annonce-12.jpg")

    serveur = lancer(scenario)
    assert serveur.chemins() == ["/robots.txt"]       # seul le robots.txt a été demandé


def test_robots_lu_avant_la_premiere_requete_et_une_seule_fois():
    async def scenario(client):
        await client.get(SITE + "/annonces/")
        await client.get(SITE + "/annonces/?page=2")

    assert lancer(scenario).chemins() == ["/robots.txt", "/annonces/", "/annonces/"]


def test_redirection_vers_adresse_interdite_non_suivie():
    reponses = {"/annonces/12": [httpx2.Response(302, headers={"Location": "/images/originaux/12.jpg"})]}

    async def scenario(client):
        with pytest.raises(AdresseInterdite):
            await client.get(SITE + "/annonces/12")

    assert "/images/originaux/12.jpg" not in lancer(scenario, reponses).chemins()


def test_crawl_delay_respecte():
    async def scenario(client):
        for _ in range(3):
            await client.get(SITE + "/annonces/")

    demandes = [d for d in lancer(scenario).demandes if d[2] == "/annonces/"]
    ecarts = [b[0] - a[0] for a, b in zip(demandes, demandes[1:])]
    assert all(ecart >= 1.0 for ecart in ecarts)


# ------------------------------------------------------------------ 429 / 503
def test_429_retarde_la_requete_suivante_du_delai_indique():
    reponses = {"/annonces/": [httpx2.Response(429, headers={"Retry-After": "7"})]}

    async def scenario(client):
        reponse = await client.get(SITE + "/annonces/")
        assert reponse.status_code == 200                # reprise automatique après l'attente

    demandes = [d for d in lancer(scenario, reponses).demandes if d[2] == "/annonces/"]
    assert len(demandes) == 2
    assert demandes[1][0] - demandes[0][0] >= 7.0


def test_429_retarde_aussi_les_autres_adresses_de_la_source():
    reponses = {"/annonces/": [httpx2.Response(429, headers={"Retry-After": "7"}), httpx2.Response(200)]}

    async def scenario(client):
        await client.get(SITE + "/annonces/")
        await client.get(SITE + "/partenaires/")

    demandes = lancer(scenario, reponses).demandes
    premier_429 = next(t for t, _, chemin, _ in demandes if chemin == "/annonces/")
    partenaires = next(t for t, _, chemin, _ in demandes if chemin == "/partenaires/")
    assert partenaires - premier_429 >= 7.0


@pytest.mark.parametrize("statut", [429, 503])
def test_sans_retry_after_attente_d_au_moins_5_secondes(statut):
    reponses = {"/annonces/": [httpx2.Response(statut)]}

    async def scenario(client):
        await client.get(SITE + "/annonces/")

    demandes = [d for d in lancer(scenario, reponses).demandes if d[2] == "/annonces/"]
    assert demandes[1][0] - demandes[0][0] >= 5.0


def test_sans_retry_after_le_delai_augmente_a_chaque_essai():
    reponses = {"/annonces/": [httpx2.Response(503), httpx2.Response(503), httpx2.Response(503)]}

    async def scenario(client):
        await client.get(SITE + "/annonces/")

    instants = [t for t, _, chemin, _ in lancer(scenario, reponses).demandes if chemin == "/annonces/"]
    ecarts = [b - a for a, b in zip(instants, instants[1:])]
    assert ecarts == [5.0, 10.0, 20.0]


# ------------------------------------------------------------------ User-Agent et sources
def test_chaque_source_recoit_son_user_agent():
    async def scenario(client):
        await client.get(SITE + "/annonces/")
        await client.get(API_COMMONS, params={"action": "query"})

    ua = {chemin: agent for _, _, chemin, agent in lancer(scenario).demandes}
    assert ua["/annonces/"] == "VigieWouri/1.0 (+G07; vigie@exemple.com)"
    assert ua["/w/api.php"].startswith("VigieWouri/1.0 (vigie@exemple.com) httpx2/")


def test_commons_ne_declenche_pas_le_robots_txt_de_wouri():
    async def scenario(client):
        await client.get(API_COMMONS)

    assert lancer(scenario).chemins() == ["/w/api.php"]


def test_source_inconnue_refusee():
    async def scenario(client):
        with pytest.raises(SourceInconnue):
            await client.get("https://exemple.com/")

    assert lancer(scenario).chemins() == []


def test_au_plus_3_requetes_simultanees_vers_commons():
    en_cours, maximum = 0, 0

    async def serveur_lent(requete):
        nonlocal en_cours, maximum
        en_cours += 1
        maximum = max(maximum, en_cours)
        await asyncio.sleep(0.01)
        en_cours -= 1
        return httpx2.Response(200, text="ok")

    async def principal():
        async with ClientVigie(CONFIG, transport=httpx2.MockTransport(serveur_lent)) as client:
            await asyncio.gather(*(client.get(API_COMMONS) for _ in range(10)))

    asyncio.run(principal())
    assert maximum == 3
