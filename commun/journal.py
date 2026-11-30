"""Table requetes : une ligne par requête envoyée par la Vigie, vers Wouri comme vers Commons.

Elle sert à prouver que la collecte a été polie (rythme, 429 reçus) et, pour le volet ASI,
à mesurer les volumes et les durées. Une adresse refusée par robots.txt n'y figure pas :
la requête n'a jamais été envoyée.
"""
from datetime import datetime

SCHEMA = """
CREATE TABLE IF NOT EXISTS requetes (
    source   TEXT    NOT NULL,          -- 'wouri' ou 'commons'
    url      TEXT    NOT NULL,
    statut   INTEGER,                   -- NULL si le serveur n'a pas répondu (erreur réseau)
    octets   INTEGER NOT NULL,
    duree_ms INTEGER NOT NULL,
    date     TEXT    NOT NULL           -- date et heure locales, format ISO 8601
)"""


class JournalRequetes:
    """À passer au client : ClientVigie(config, journal=JournalRequetes(connexion))."""

    def __init__(self, connexion):
        self.connexion = connexion
        self.connexion.execute(SCHEMA)

    def __call__(self, source, url, statut, octets, duree_ms):
        self.connexion.execute(
            "INSERT INTO requetes (source, url, statut, octets, duree_ms, date) VALUES (?, ?, ?, ?, ?, ?)",
            (source, url, statut, octets, duree_ms, datetime.now().isoformat(timespec="seconds")))
        self.connexion.commit()                # écrit tout de suite : rien n'est perdu si la Vigie plante
