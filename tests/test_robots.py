"""Tests du robots.txt, sans le site : on utilise la copie enregistrée dans tests/donnees/."""
from pathlib import Path

import pytest

from commun.robots import AdresseInterdite, ReglesRobots, RobotsIndisponible

TEXTE = (Path(__file__).parent / "donnees" / "robots.txt").read_text(encoding="utf-8")
UA = "VigieWouri/1.0 (+G07; contact@exemple.com)"
SITE = "http://127.0.0.1:8000"


@pytest.fixture
def regles():
    return ReglesRobots.depuis_reponse(200, TEXTE, UA)


@pytest.mark.parametrize("chemin", [
    "/recherche",
    "/recherche?q=senghor",
    "/images/originaux/annonce-12.jpg",
])
def test_adresses_interdites(regles, chemin):
    assert not regles.autorise(SITE + chemin)
    with pytest.raises(AdresseInterdite):
        regles.verifier(SITE + chemin)


@pytest.mark.parametrize("chemin", ["/", "/annonces/", "/annonces/?page=2", "/images/800/annonce-12.jpg"])
def test_adresses_autorisees(regles, chemin):
    assert regles.autorise(SITE + chemin)
    regles.verifier(SITE + chemin)          # ne lève rien


def test_crawl_delay(regles):
    assert regles.crawl_delay == 1.0


def test_le_bloc_gptbot_ne_nous_concerne_pas(regles):
    # Le "Disallow: /" vise GPTBot et CCBot ; la Vigie relève du bloc "User-agent: *".
    assert regles.autorise(SITE + "/annonces/")
    gptbot = ReglesRobots(TEXTE, "GPTBot/1.0")
    assert not gptbot.autorise(SITE + "/annonces/")


def test_robots_absent_tout_est_autorise():
    regles = ReglesRobots.depuis_reponse(404, "", UA)
    assert regles.autorise(SITE + "/recherche")
    assert regles.crawl_delay == 0


def test_robots_en_erreur_serveur_on_arrete():
    with pytest.raises(RobotsIndisponible):
        ReglesRobots.depuis_reponse(503, "", UA)
