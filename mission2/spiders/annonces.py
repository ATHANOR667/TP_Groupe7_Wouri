"""Spider « annonces » : liste paginée -> fiches -> pages partenaires.

Il extrait sans rien valider ni enregistrer : il produit des éléments (dictionnaires) avec un
champ "type" (annonce, partenaire, photo, photo_ville, controle) que les pipelines traitent.

Données de la fiche : le JSON-LD est la source structurée (prix numérique, ISBN, état),
le HTML complète (auteur, ville, date de publication, description) et sert de secours.
"""
import json
import re
from datetime import date
from urllib.parse import urlsplit

import scrapy

from commun.config import charger_config


def chemin_de(url):
    """Chemin + paramètres, comme le site les utilise pour calculer le jeton : /annonces/?page=2."""
    morceaux = urlsplit(url)
    return morceaux.path + (f"?{morceaux.query}" if morceaux.query else "")


def texte(selection):
    """Tout le texte d'une sélection, espaces normalisés ('' si absente)."""
    return re.sub(r"\s+", " ", " ".join(selection.css("::text").getall())).strip()


def apres_deux_points(valeur):
    """'État : usé' -> 'usé'."""
    return valeur.split(":", 1)[1].strip() if ":" in valeur else valeur.strip()


def largeurs_srcset(response, srcset):
    """'/a-400.jpg 400w, /a-800.jpg 800w' -> [(adresse absolue, 400), (adresse absolue, 800)]."""
    resultat = []
    for morceau in (srcset or "").split(","):
        parties = morceau.split()
        if len(parties) == 2 and parties[1].endswith("w") and parties[1][:-1].isdigit():
            resultat.append((response.urljoin(parties[0]), int(parties[1][:-1])))
    return resultat


class AnnoncesSpider(scrapy.Spider):
    name = "annonces"

    def __init__(self, site=None, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.site = (site or charger_config().wouri_url).rstrip("/")
        self.jour = date.today().isoformat()

    async def start(self):
        yield scrapy.Request(f"{self.site}/annonces/", callback=self.parse_liste)
        # La liste des partenaires garantit d'avoir aussi ceux qui n'ont aucune annonce en ligne.
        yield scrapy.Request(f"{self.site}/partenaires/", callback=self.parse_liste_partenaires)

    # ------------------------------------------------------------------ jetons de contrôle
    def controle(self, response):
        jeton = response.css('meta[name="wouri-controle"]::attr(content)').get()
        if jeton:
            return {"type": "controle", "chemin": chemin_de(response.url), "jeton": jeton,
                    "jour": self.jour, "source": "html"}
        self.logger.warning("Pas de jeton de contrôle sur %s", response.url)
        return None

    # ------------------------------------------------------------------ pages
    def parse_liste(self, response):
        if element := self.controle(response):
            yield element
        for lien in response.css("li.carte h2 a::attr(href)").getall():
            yield response.follow(lien, callback=self.parse_fiche)
        suivante = response.css('nav.pagination a[rel="next"]::attr(href)').get()
        if suivante:
            yield response.follow(suivante, callback=self.parse_liste)

    def parse_liste_partenaires(self, response):
        if element := self.controle(response):
            yield element
        for lien in response.css("ul.partenaires a::attr(href)").getall():
            yield response.follow(lien, callback=self.parse_partenaire)

    def parse_fiche(self, response):
        if element := self.controle(response):
            yield element

        brut = response.css('script[type="application/ld+json"]::text').get()
        ld = json.loads(brut) if brut else {}
        offre = ld.get("offers", {})
        details = {texte(ligne.css("th")): texte(ligne.css("td")) for ligne in response.css("table.details tr")}
        vendeur = response.css("p.vendeur")
        ville = re.search(r"\(([^()]+)\)\s*$", texte(vendeur))
        identifiant = details.get("Référence") or ld.get("sku")

        prix_html = texte(response.css("p.prix"))
        if offre.get("price") is not None and re.sub(r"\D", "", prix_html) != str(offre["price"]):
            self.logger.warning("%s : prix du JSON-LD (%s) différent du HTML (%s)",
                                identifiant, offre["price"], prix_html)

        yield {
            "type": "annonce",
            "id": identifiant,
            "url": response.url,
            "titre": texte(response.css("article.annonce h1")) or ld.get("name"),
            "auteur": texte(response.css("p.auteur")) or None,
            "isbn": details.get("ISBN") or ld.get("isbn"),
            "prix": offre.get("price", prix_html),
            "etat": offre.get("itemCondition") or apres_deux_points(texte(response.css("p.etat"))),
            "partenaire": vendeur.css("a::attr(href)").get("").rstrip("/").rsplit("/", 1)[-1],
            "partenaire_nom": texte(vendeur.css("a")) or offre.get("seller", {}).get("name"),
            "ville": ville.group(1) if ville else None,
            "publiee": details.get("Publiée le"),
            "description": texte(response.css("p.description")),
        }

        # Photo principale dans toutes ses tailles ; les suivantes sont chargées par JavaScript (mission 3).
        for url, largeur in largeurs_srcset(response, response.css("img.photo-principale::attr(srcset)").get()):
            yield {"type": "photo", "annonce": identifiant, "url": url, "largeur": largeur}

        lien_partenaire = vendeur.css("a::attr(href)").get()
        if lien_partenaire:
            yield response.follow(lien_partenaire, callback=self.parse_partenaire)   # doublons filtrés par Scrapy

    def parse_partenaire(self, response):
        if element := self.controle(response):
            yield element
        section = response.css("section.partenaire")
        adresse = [morceau.strip() for morceau in texte(section.css("p.adresse")).split(",")]
        depuis = re.search(r"\d{4}-\d{2}-\d{2}", texte(section.css("p.depuis")))
        identifiant = section.attrib.get("data-id")
        yield {
            "type": "partenaire",
            "id": identifiant,
            "slug": chemin_de(response.url).rstrip("/").rsplit("/", 1)[-1],
            "nom": texte(section.css("h1")),
            "quartier": adresse[0] if len(adresse) > 1 else None,
            "ville": adresse[-1],
            "depuis": depuis.group(0) if depuis else None,
            "description": texte(section.css(":scope > p:not([class])")),
            "nb_annonces": texte(section.css("p.nb-annonces")),
        }
        for img in section.css("div.photos-ville img"):
            for url, largeur in largeurs_srcset(response, img.attrib.get("srcset")):
                yield {"type": "photo_ville", "partenaire": identifiant, "url": url, "largeur": largeur}
