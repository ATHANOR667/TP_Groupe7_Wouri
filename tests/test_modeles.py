"""Le modèle accepte une annonce correcte et rejette chaque type de donnée incohérente."""
from datetime import date

import pytest
from pydantic import ValidationError

from mission2.modeles import Annonce, Etat, Partenaire, Photo

CORRECTE = {
    "id": "A0042", "url": "http://127.0.0.1:8000/annonce/le-vieux-negre-a0042",
    "titre": "Le vieux nègre", "auteur": "Ferdinand Oyono", "isbn": "978-0-306-40615-7",
    "prix": "12 000 FCFA", "etat": "Bon état", "partenaire": "librairie-du-wouri",
    "partenaire_nom": "Librairie du Wouri", "ville": "Douala", "publiee": "2026-10-03",
    "description": "  Dos légèrement marqué.  ",
}


def annonce(**modifs):
    return Annonce(**{**CORRECTE, **modifs})


def test_annonce_correcte_et_normalisee():
    a = annonce()
    assert a.isbn == "9780306406157"           # tirets retirés
    assert a.prix == 12000                     # texte de la page converti en entier
    assert a.etat is Etat.BON_ETAT             # majuscule tolérée
    assert a.publiee == date(2026, 10, 3)
    assert a.description == "Dos légèrement marqué."


def test_prix_deja_entier_accepte():               # cas du JSON-LD
    assert annonce(prix=8500).prix == 8500


def test_isbn_10_accepte():
    assert annonce(isbn="0-306-40615-2").isbn == "0306406152"


@pytest.mark.parametrize("modif, champ", [
    ({"isbn": "9780306406158"}, "isbn"),            # clé de contrôle fausse
    ({"isbn": "12345"}, "isbn"),
    ({"prix": 0}, "prix"),
    ({"prix": -500}, "prix"),
    ({"prix": "gratuit"}, "prix"),
    ({"etat": "comme neuf"}, "etat"),               # hors des trois états connus
    ({"titre": "   "}, "titre"),
    ({"url": "pas une adresse"}, "url"),
    ({"publiee": "2026-13-45"}, "publiee"),
    ({"id": "A 42"}, "id"),
    ({"prix_promo": 9000}, "prix_promo"),           # champ inconnu : faute de frappe dans le spider
])
def test_annonce_incoherente_rejetee(modif, champ):
    with pytest.raises(ValidationError) as erreur:
        annonce(**modif)
    assert champ in {str(e["loc"][0]) for e in erreur.value.errors()}


def test_etat_libelle_et_couleur():
    assert [(e.label(), e.color()) for e in Etat] == [
        ("Neuf", "succes"), ("Bon état", "info"), ("Usé", "attention")]


def test_partenaire():
    p = Partenaire(id="P03", slug="librairie-du-wouri", nom="Librairie du Wouri", ville="Douala",
                   quartier="Akwa", depuis="2026-09-12", nb_annonces="17 annonces en ligne")
    assert p.nb_annonces == 17 and p.depuis == date(2026, 9, 12)
    with pytest.raises(ValidationError):
        Partenaire(id="P03", slug="x", nom="x", ville="Douala", nb_annonces=-1)


def test_photo():
    assert Photo(annonce="A0042", url="http://127.0.0.1:8000/images/a/p1-800.jpg", largeur=800).largeur == 800
    with pytest.raises(ValidationError):
        Photo(annonce="A0042", url="http://127.0.0.1:8000/images/a/p1-800.jpg", largeur=0)
