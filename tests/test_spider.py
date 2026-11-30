"""Le spider sur de vraies pages enregistrées (tests/donnees/), sans le site."""
from pathlib import Path

import pytest
from scrapy import Request
from scrapy.http import HtmlResponse

from mission2.modeles import Annonce, Partenaire, Photo
from mission2.spiders.annonces import AnnoncesSpider, chemin_de

SITE = "http://127.0.0.1:8000"
DONNEES = Path(__file__).parent / "donnees"


def page(nom, chemin):
    url = SITE + chemin
    return HtmlResponse(url=url, body=(DONNEES / nom).read_bytes(), encoding="utf-8", request=Request(url))


@pytest.fixture
def spider():
    return AnnoncesSpider(site=SITE)


def par_type(sortie):
    """Sépare les éléments produits (par type) et les requêtes à suivre."""
    elements, requetes = {}, []
    for x in sortie:
        if isinstance(x, Request):
            requetes.append(x)
        else:
            elements.setdefault(x["type"], []).append(x)
    return elements, requetes


def sans_type(element):
    return {k: v for k, v in element.items() if k != "type"}


# ------------------------------------------------------------------ liste
def test_liste_premiere_page(spider):
    elements, requetes = par_type(spider.parse_liste(page("liste_page1.html", "/annonces/")))
    fiches = [r for r in requetes if r.callback == spider.parse_fiche]
    suivantes = [r for r in requetes if r.callback == spider.parse_liste]
    assert len(fiches) == 12
    assert fiches[0].url == SITE + "/annonce/le-dernier-train-d-ebolowa-a0001"
    assert [r.url for r in suivantes] == [SITE + "/annonces/?page=2"]
    assert elements["controle"][0]["chemin"] == "/annonces/"


def test_derniere_page_arrete_la_pagination(spider):
    _, requetes = par_type(spider.parse_liste(page("liste_derniere.html", "/annonces/?page=14")))
    assert [r for r in requetes if r.callback == spider.parse_liste] == []
    assert len([r for r in requetes if r.callback == spider.parse_fiche]) == 2


# ------------------------------------------------------------------ fiche
def test_fiche(spider):
    elements, requetes = par_type(spider.parse_fiche(page("fiche.html", "/annonce/le-dernier-train-d-ebolowa-a0001")))
    a = Annonce(**sans_type(elements["annonce"][0]))        # le modèle Pydantic accepte ce qui est extrait
    assert (a.id, a.titre, a.auteur, a.isbn, a.prix, a.etat.value) == (
        "A0001", "Le dernier train d'Ebolowa", "Grâce Eto'o", "9782502941227", 11500, "usé")
    assert (a.partenaire, a.partenaire_nom, a.ville, str(a.publiee)) == (
        "bouquinerie-nde", "Bouquinerie Ndé", "Bafoussam", "2026-11-12")
    assert a.description == "Dos légèrement marqué."

    photos = [Photo(**sans_type(p)) for p in elements["photo"]]
    assert [p.largeur for p in photos] == [400, 800, 1200]
    assert str(photos[0].url) == SITE + "/images/a/p4bda329763-400.jpg"

    assert [r.url for r in requetes] == [SITE + "/partenaire/bouquinerie-nde"]
    assert elements["controle"][0] == {"type": "controle", "chemin": "/annonce/le-dernier-train-d-ebolowa-a0001",
                                       "jeton": "56bd93ca4b1451fd", "jour": spider.jour, "source": "html"}


# ------------------------------------------------------------------ partenaire
def test_partenaire(spider):
    elements, _ = par_type(spider.parse_partenaire(page("partenaire.html", "/partenaire/bouquinerie-nde")))
    p = Partenaire(**sans_type(elements["partenaire"][0]))
    assert (p.id, p.slug, p.nom, p.quartier, p.ville, str(p.depuis), p.nb_annonces) == (
        "P03", "bouquinerie-nde", "Bouquinerie Ndé", "Tamdja", "Bafoussam", "2026-09-22", 21)
    assert p.description.startswith("Librairie installée à Bafoussam")
    assert len(elements["photo_ville"]) == 6                 # 2 photos x 3 tailles
    assert elements["controle"][0]["jeton"] == "c2ce08e18a9ba64f"


def test_liste_des_partenaires(spider):
    html = (b'<html><head><meta name="wouri-controle" content="0123456789abcdef"></head><body>'
            b'<ul class="partenaires"><li><a href="/partenaire/a">A</a>, Douala</li>'
            b'<li><a href="/partenaire/b">B</a>, Yaound\xc3\xa9</li></ul></body></html>')
    reponse = HtmlResponse(url=SITE + "/partenaires/", body=html, encoding="utf-8")
    _, requetes = par_type(spider.parse_liste_partenaires(reponse))
    assert [r.url for r in requetes] == [SITE + "/partenaire/a", SITE + "/partenaire/b"]


def test_page_sans_jeton_signalee(spider):
    reponse = HtmlResponse(url=SITE + "/annonces/", body=b"<html><body></body></html>", encoding="utf-8")
    elements, _ = par_type(spider.parse_liste(reponse))
    assert "controle" not in elements


def test_chemin_du_jeton():
    assert chemin_de(SITE + "/annonces/?page=2") == "/annonces/?page=2"
    assert chemin_de(SITE + "/annonce/x-a0001") == "/annonce/x-a0001"
