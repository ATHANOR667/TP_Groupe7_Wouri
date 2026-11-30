"""La table requetes reçoit une ligne par requête envoyée, et aucune pour une adresse refusée."""
import asyncio

import httpx2
import pytest

from commun.base import ouvrir_base
from commun.client import ClientVigie
from commun.journal import JournalRequetes
from commun.robots import AdresseInterdite
from tests.test_client import API_COMMONS, CONFIG, ROBOTS, SITE, TempsSimule


def executer(scenario, serveur):
    connexion = ouvrir_base(":memory:")
    temps = TempsSimule()

    async def principal():
        async with ClientVigie(CONFIG, journal=JournalRequetes(connexion), transport=httpx2.MockTransport(serveur),
                               horloge=temps.horloge, dormir=temps.dormir) as client:
            await scenario(client)

    asyncio.run(principal())
    return connexion.execute("SELECT source, url, statut, octets, duree_ms, date FROM requetes").fetchall()


def serveur_simple(requete):
    if requete.url.path == "/robots.txt":
        return httpx2.Response(200, text=ROBOTS)
    return httpx2.Response(200, text="bonjour")            # 7 octets


def test_une_ligne_par_requete_avec_toutes_les_colonnes():
    async def scenario(client):
        await client.get(SITE + "/annonces/")
        await client.get(API_COMMONS)

    lignes = executer(scenario, serveur_simple)
    assert [(s, u, st) for s, u, st, *_ in lignes] == [
        ("wouri", SITE + "/robots.txt", 200),
        ("wouri", SITE + "/annonces/", 200),
        ("commons", API_COMMONS, 200),
    ]
    source, url, statut, octets, duree_ms, date = lignes[1]
    assert octets == 7 and duree_ms >= 0 and date[:2] == "20"


def test_adresse_interdite_absente_du_journal():
    async def scenario(client):
        with pytest.raises(AdresseInterdite):
            await client.get(SITE + "/recherche")

    assert [url for _, url, *_ in executer(scenario, serveur_simple)] == [SITE + "/robots.txt"]


def test_chaque_essai_apres_429_est_enregistre():
    reponses = [httpx2.Response(429, headers={"Retry-After": "2"}), httpx2.Response(200, text="ok")]

    def serveur(requete):
        return reponses.pop(0)

    async def scenario(client):
        await client.get(API_COMMONS)

    assert [statut for _, _, statut, *_ in executer(scenario, serveur)] == [429, 200]


def test_erreur_reseau_enregistree_sans_statut():
    essais = []

    def serveur(requete):
        essais.append(1)
        if len(essais) == 1:
            raise httpx2.ConnectError("serveur injoignable", request=requete)
        return httpx2.Response(200, text="ok")

    async def scenario(client):
        await client.get(API_COMMONS)

    assert [(statut, octets) for _, _, statut, octets, *_ in executer(scenario, serveur)] == [(None, 0), (200, 2)]


def test_l_adresse_enregistree_contient_les_parametres():
    async def scenario(client):
        await client.get(API_COMMONS, params={"action": "query", "format": "json"})

    assert [url for _, url, *_ in executer(scenario, serveur_simple)] == [API_COMMONS + "?action=query&format=json"]
