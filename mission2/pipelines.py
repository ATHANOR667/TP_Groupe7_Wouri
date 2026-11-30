"""Pipelines de la mission 2 : chaque élément produit par le spider passe par les deux, dans l'ordre.

1. Validation : le modèle Pydantic du type d'élément l'accepte ou le rejette.
   Un rejet est journalisé (journal Scrapy + table rejets) et n'entre pas en base.
2. Enregistrement SQLite, avec la date de collecte.
   Une seconde collecte le même jour remplace les lignes du jour au lieu de les dupliquer.
"""
import json
import logging
from datetime import datetime

from pydantic import ValidationError
from scrapy.exceptions import DropItem

from commun.base import BASE, ouvrir_base
from mission2.modeles import MODELES

journal = logging.getLogger("vigie.rejets")

SCHEMA = """
CREATE TABLE IF NOT EXISTS annonces (
    id TEXT NOT NULL, jour TEXT NOT NULL,          -- jour = date de collecte
    url TEXT, titre TEXT, auteur TEXT, isbn TEXT,
    prix INTEGER,                                   -- prix SAISI (FCFA), comparé en mission 5
    etat TEXT, partenaire TEXT, partenaire_nom TEXT, ville TEXT, publiee TEXT, description TEXT,
    PRIMARY KEY (id, jour)
);
CREATE TABLE IF NOT EXISTS partenaires (
    id TEXT NOT NULL, jour TEXT NOT NULL,
    slug TEXT, nom TEXT, ville TEXT, quartier TEXT, depuis TEXT, description TEXT, nb_annonces INTEGER,
    PRIMARY KEY (id, jour)
);
CREATE TABLE IF NOT EXISTS photos (
    annonce TEXT NOT NULL, url TEXT NOT NULL, largeur INTEGER NOT NULL,
    source TEXT NOT NULL,                           -- html (mission 2) ou rendu (mission 3)
    premier_jour TEXT NOT NULL, dernier_jour TEXT NOT NULL,   -- dernier_jour : pour la purge (volet ASI)
    PRIMARY KEY (annonce, url)
);
CREATE TABLE IF NOT EXISTS photos_ville (
    partenaire TEXT NOT NULL, url TEXT NOT NULL, largeur INTEGER NOT NULL,
    premier_jour TEXT NOT NULL, dernier_jour TEXT NOT NULL,
    PRIMARY KEY (partenaire, url)
);
CREATE TABLE IF NOT EXISTS controles (
    chemin TEXT NOT NULL, jeton TEXT NOT NULL, jour TEXT NOT NULL, source TEXT NOT NULL,
    PRIMARY KEY (chemin, jour, source)
);
CREATE TABLE IF NOT EXISTS rejets (
    jour TEXT NOT NULL, type TEXT NOT NULL, cle TEXT NOT NULL,   -- cle : identifiant ou adresse
    erreurs TEXT NOT NULL, element TEXT NOT NULL, horodatage TEXT NOT NULL,
    PRIMARY KEY (jour, type, cle)
);
"""


class ValidationPipeline:
    def process_item(self, item):
        type_ = item.get("type")
        modele = MODELES.get(type_)
        if modele is None:
            raise DropItem(f"type d'élément inconnu : {type_!r}")
        donnees = {k: v for k, v in item.items() if k != "type"}
        try:
            valide = modele(**donnees)
        except ValidationError as erreur:
            erreurs = "; ".join(f"{'.'.join(map(str, e['loc']))} : {e['msg']}" for e in erreur.errors())
            journal.warning("REJET %s %s : %s", type_, donnees.get("id") or donnees.get("url"), erreurs)
            item["_rejet"] = erreurs                  # transmis au pipeline SQLite pour la table rejets
            return item
        return {"type": type_, **valide.model_dump(mode="json")}


class SQLitePipeline:
    def __init__(self, crawler):
        self.crawler = crawler
        self.connexion = None

    @classmethod
    def from_crawler(cls, crawler):
        return cls(crawler)

    def open_spider(self):
        self.connexion = ouvrir_base(self.crawler.settings.get("VIGIE_BASE") or BASE)
        self.connexion.executescript(SCHEMA)
        self.jour = self.crawler.spider.jour
        self.compteurs = {}

    def close_spider(self):
        self.connexion.close()
        resume = ", ".join(f"{n} {t}" for t, n in sorted(self.compteurs.items()))
        logging.getLogger("vigie").info("Enregistré en base : %s", resume or "rien")

    def process_item(self, item):
        if "_rejet" in item:
            self._rejet(item)
            raise DropItem(f"rejeté : {item['_rejet']}")
        type_ = item.pop("type")
        getattr(self, f"_{type_}")(item)
        self.connexion.commit()                         # commit à chaque élément : la base n'est jamais bloquée
        self.compteurs[type_] = self.compteurs.get(type_, 0) + 1
        return {"type": type_, **item}

    # ------------------------------------------------------------------ une méthode par type d'élément
    def _annonce(self, a):
        self.connexion.execute(
            "INSERT OR REPLACE INTO annonces (id, jour, url, titre, auteur, isbn, prix, etat, partenaire, "
            "partenaire_nom, ville, publiee, description) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (a["id"], self.jour, a["url"], a["titre"], a["auteur"], a["isbn"], a["prix"], a["etat"],
             a["partenaire"], a["partenaire_nom"], a["ville"], a["publiee"], a["description"]))

    def _partenaire(self, p):
        self.connexion.execute(
            "INSERT OR REPLACE INTO partenaires (id, jour, slug, nom, ville, quartier, depuis, description, "
            "nb_annonces) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (p["id"], self.jour, p["slug"], p["nom"], p["ville"], p["quartier"], p["depuis"], p["description"],
             p["nb_annonces"]))

    def _photo(self, p):
        self.connexion.execute(
            "INSERT INTO photos (annonce, url, largeur, source, premier_jour, dernier_jour) "
            "VALUES (?, ?, ?, 'html', ?, ?) "
            "ON CONFLICT (annonce, url) DO UPDATE SET dernier_jour = excluded.dernier_jour",
            (p["annonce"], p["url"], p["largeur"], self.jour, self.jour))

    def _photo_ville(self, p):
        self.connexion.execute(
            "INSERT INTO photos_ville (partenaire, url, largeur, premier_jour, dernier_jour) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT (partenaire, url) DO UPDATE SET dernier_jour = excluded.dernier_jour",
            (p["partenaire"], p["url"], p["largeur"], self.jour, self.jour))

    def _controle(self, c):
        self.connexion.execute("INSERT OR REPLACE INTO controles (chemin, jeton, jour, source) VALUES (?, ?, ?, ?)",
                               (c["chemin"], c["jeton"], c["jour"], c["source"]))

    def _rejet(self, item):
        donnees = {k: v for k, v in item.items() if k not in ("type", "_rejet")}
        self.connexion.execute(
            "INSERT OR REPLACE INTO rejets (jour, type, cle, erreurs, element, horodatage) VALUES (?, ?, ?, ?, ?, ?)",
            (self.jour, item.get("type", "?"), str(donnees.get("id") or donnees.get("url") or "?"), item["_rejet"],
             json.dumps(donnees, ensure_ascii=False, default=str), datetime.now().isoformat(timespec="seconds")))
        self.connexion.commit()
