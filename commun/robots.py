"""Règles du robots.txt du site Wouri : adresses interdites et Crawl-delay.

Ce module ne fait pas lui-même la requête : le client (client.py) télécharge le robots.txt
avant toute autre requête vers Wouri, puis construit les règles avec depuis_reponse().
Ainsi la lecture du robots.txt passe, comme les autres requêtes, par la table requetes.

Le robots.txt ne vaut que pour Wouri. Commons relève de la politique des API de Wikimedia.
"""
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser


class AdresseInterdite(Exception):
    """L'adresse demandée est interdite par le robots.txt : la requête n'est pas envoyée."""


class RobotsIndisponible(Exception):
    """Le robots.txt n'a pas pu être lu (erreur serveur) : par prudence, on ne collecte rien."""


class ReglesRobots:
    def __init__(self, texte, user_agent):
        self.user_agent = user_agent
        self._analyseur = RobotFileParser()
        self._analyseur.parse(texte.splitlines())

    @classmethod
    def depuis_reponse(cls, statut, texte, user_agent):
        """Règles à appliquer selon la réponse obtenue sur /robots.txt (RFC 9309, section 2.3.1).

        - 2xx : on applique le fichier ;
        - 4xx : pas de robots.txt, donc aucune restriction ;
        - 5xx : le site ne répond pas correctement, on considère que tout est interdit.
        """
        if 200 <= statut < 300:
            return cls(texte, user_agent)
        if 400 <= statut < 500:
            return cls("", user_agent)
        raise RobotsIndisponible(f"robots.txt inaccessible (statut {statut}) : collecte arrêtée par prudence")

    def autorise(self, url):
        return self._analyseur.can_fetch(self.user_agent, url)

    def verifier(self, url):
        """Lève AdresseInterdite si l'adresse est interdite. À appeler AVANT d'envoyer la requête."""
        if not self.autorise(url):
            raise AdresseInterdite(f"interdit par robots.txt : {urlsplit(url).path}")

    @property
    def crawl_delay(self):
        """Délai minimal entre deux requêtes, en secondes (0 si le robots.txt n'en fixe pas)."""
        return float(self._analyseur.crawl_delay(self.user_agent) or 0)
