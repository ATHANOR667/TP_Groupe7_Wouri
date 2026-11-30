"""Mission 1 : vérification du module commun sur les vraies sources (quelques requêtes seulement).

Usage :
    python mission1_verification.py

Envoie 4 requêtes au plus (robots.txt et page d'accueil de Wouri, une requête d'information à
l'API de Commons), tente une adresse interdite, puis affiche ce que la table requetes a enregistré.
"""
import asyncio
import sys

from commun.base import ouvrir_base
from commun.client import ClientVigie
from commun.config import ConfigurationInvalide, charger_config
from commun.journal import JournalRequetes
from commun.robots import AdresseInterdite

API_COMMONS = "https://commons.wikimedia.org/w/api.php"


async def verifier(client):
    wouri = client.config.wouri_url
    reponse = await client.get(wouri + "/")
    print(f"Wouri    {reponse.status_code}  {wouri}/  ({len(reponse.content)} octets)")
    print(f"         Crawl-delay appliqué : {client.limiteurs['wouri'].delai} s")

    try:
        await client.get(wouri + "/recherche")
        print("ERREUR   /recherche aurait dû être refusée")
        return False
    except AdresseInterdite as erreur:
        print(f"Refusée  {erreur} (aucune requête envoyée)")

    reponse = await client.get(API_COMMONS, params={"action": "query", "meta": "siteinfo", "format": "json"})
    nom = reponse.json().get("query", {}).get("general", {}).get("sitename", "?") if reponse.is_success else "?"
    print(f"Commons  {reponse.status_code}  {API_COMMONS}  (site : {nom})")
    return True


async def principal():
    try:
        config = charger_config()
    except ConfigurationInvalide as erreur:
        print(f"Configuration : {erreur}")
        return 1
    print(f"Groupe {config.groupe} – User-Agent Wouri : VigieWouri/1.0 (+{config.groupe}; …)\n")

    connexion = ouvrir_base()
    journal = JournalRequetes(connexion)                 # crée la table si elle n'existe pas
    debut = connexion.execute("SELECT COALESCE(MAX(rowid), 0) FROM requetes").fetchone()[0]
    async with ClientVigie(config, journal=journal) as client:
        ok = await verifier(client)

    print("\nTable requetes (lignes ajoutées par cette exécution) :")
    for ligne in connexion.execute("SELECT source, statut, octets, duree_ms, date, url FROM requetes "
                                   "WHERE rowid > ? ORDER BY rowid", (debut,)):
        print("  {:<8} {!s:>4} {:>7} o {:>5} ms  {}  {}".format(*ligne))
    connexion.close()
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(principal()))
