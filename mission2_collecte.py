"""Mission 2 : collecte des annonces, des partenaires, des photos et des jetons (Scrapy).

Usage :
    python mission2_collecte.py

Équivaut à « scrapy crawl annonces », puis affiche un résumé tiré de la base.
Code de sortie 1 si la collecte a échoué ou n'a rien rapporté (pour cron / la mission 6).
"""
import os
import sys
import time
from datetime import date

os.environ.setdefault("SCRAPY_SETTINGS_MODULE", "mission2.settings")

from scrapy.crawler import CrawlerProcess                     # noqa: E402  (après le réglage ci-dessus)
from scrapy.utils.project import get_project_settings        # noqa: E402

from commun.base import BASE, ouvrir_base                    # noqa: E402
from commun.config import ConfigurationInvalide, charger_config   # noqa: E402
from commun.journal import JournalRequetes                    # noqa: E402
from mission2.spiders.annonces import AnnoncesSpider          # noqa: E402


def compter(connexion, sql, *parametres):
    return connexion.execute(sql, parametres).fetchone()[0]


def resume(connexion, jour, premiere_requete, duree, fin):
    print(f"\n=== Mission 2 : collecte du {jour} ({duree:.0f} s, fin : {fin})")
    for libelle, sql in [
        ("Annonces", "SELECT COUNT(*) FROM annonces WHERE jour = ?"),
        ("Partenaires", "SELECT COUNT(*) FROM partenaires WHERE jour = ?"),
        ("Photos d'annonces", "SELECT COUNT(*) FROM photos WHERE dernier_jour = ?"),
        ("Photos de ville", "SELECT COUNT(*) FROM photos_ville WHERE dernier_jour = ?"),
        ("Jetons de contrôle", "SELECT COUNT(*) FROM controles WHERE jour = ? AND source = 'html'"),
        ("Rejets", "SELECT COUNT(*) FROM rejets WHERE jour = ?"),
    ]:
        print(f"  {libelle:<20} {compter(connexion, sql, jour)}")

    statuts = connexion.execute("SELECT statut, COUNT(*) FROM requetes WHERE rowid > ? GROUP BY statut "
                                "ORDER BY statut", (premiere_requete,)).fetchall()
    detail = ", ".join(f"{n} × {statut if statut is not None else 'erreur réseau'}" for statut, n in statuts)
    print(f"  {'Requêtes envoyées':<20} {sum(n for _, n in statuts)} ({detail})")

    for type_, cle, erreurs in connexion.execute("SELECT type, cle, erreurs FROM rejets WHERE jour = ?", (jour,)):
        print(f"  REJET {type_} {cle} : {erreurs}")


def main():
    try:
        charger_config()                         # vérifie le .env avant de lancer quoi que ce soit
    except ConfigurationInvalide as erreur:
        print(f"Configuration : {erreur}")
        return 1

    connexion = ouvrir_base(BASE)
    JournalRequetes(connexion)                   # crée la table requetes si besoin
    premiere_requete = compter(connexion, "SELECT COALESCE(MAX(rowid), 0) FROM requetes")

    debut = time.monotonic()
    processus = CrawlerProcess(get_project_settings())
    crawler = processus.create_crawler(AnnoncesSpider)
    processus.crawl(crawler)
    processus.start()
    duree = time.monotonic() - debut

    jour = date.today().isoformat()
    fin = crawler.stats.get_value("finish_reason") if crawler.stats else "inconnue"
    resume(connexion, jour, premiere_requete, duree, fin)
    nb_annonces = compter(connexion, "SELECT COUNT(*) FROM annonces WHERE jour = ?", jour)
    connexion.close()
    return 0 if fin == "finished" and nb_annonces > 0 else 1


if __name__ == "__main__":
    sys.exit(main())
