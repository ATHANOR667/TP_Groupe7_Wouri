"""Mission 3 : captures des fiches telles que l'acheteur les voit, puis API de l'espace partenaire.

Usage :
    python mission3_captures.py               # toutes les annonces de la dernière collecte (mission 2)
    python mission3_captures.py --limite 5    # essai sur 5 annonces seulement

Chaque requête du navigateur passe par le client de la mission 1 (environ 5 par fiche à 1 par seconde).
Code de sortie 1 si aucune capture n'a réussi ou si l'espace partenaire a échoué.
"""
import argparse
import asyncio
import logging
import sys
import time
from datetime import date

from commun.base import ouvrir_base
from commun.client import ClientVigie
from commun.config import ConfigurationInvalide, charger_config
from commun.journal import JournalRequetes
from mission2.pipelines import SCHEMA as SCHEMA_MISSION2
from mission3 import captures, espace
from mission3.navigateur import navigateur

journal = logging.getLogger("vigie.mission3")


def compter(connexion, sql, *parametres):
    return connexion.execute(sql, parametres).fetchone()[0]


async def capturer_tout(nav, connexion, annonces, jour):
    page = await nav.contexte.new_page()
    reussies, echecs = 0, []
    for rang, (annonce, url) in enumerate(annonces, 1):
        try:
            capture = await captures.capturer_fiche(page, annonce, url, jour)
            captures.enregistrer(connexion, capture, nav.description)
            reussies += 1
            etat = "" if capture["complete"] else "  (rendu incomplet)"
            print(f"  [{rang}/{len(annonces)}] {annonce}  {capture['sha256'][:12]}…{etat}", flush=True)
        except Exception as erreur:                       # une fiche en échec n'arrête pas les autres
            echecs.append(annonce)
            journal.error("%s : capture impossible (%s)", annonce, erreur)
    await page.close()
    return reussies, echecs


async def espace_partenaire(nav, client, connexion, config, jour):
    requete = await espace.se_connecter(nav.contexte, config.wouri_url, config.groupe, config.mot_de_passe)
    print(f"  API observée : {requete['methode']} {requete['url']}  en-têtes : {sorted(requete['entetes'])}")
    donnees = await espace.rejouer_api(client, requete)
    enregistrees, rejetees = espace.enregistrer_statistiques(connexion, donnees, jour)
    print(f"  Rejeu direct : {enregistrees} lignes de statistiques enregistrées, {len(rejetees)} rejetées")
    await client.get(f"{config.wouri_url}/espace/deconnexion")
    return enregistrees


async def principal(limite):
    try:
        config = charger_config()
    except ConfigurationInvalide as erreur:
        print(f"Configuration : {erreur}")
        return 1
    jour = date.today().isoformat()
    connexion = ouvrir_base()
    connexion.executescript(SCHEMA_MISSION2)
    connexion.execute(captures.SCHEMA)
    connexion.execute(espace.SCHEMA)
    journal_requetes = JournalRequetes(connexion)
    premiere_requete = compter(connexion, "SELECT COALESCE(MAX(rowid), 0) FROM requetes")

    annonces = connexion.execute(
        "SELECT id, url FROM annonces WHERE jour = (SELECT MAX(jour) FROM annonces) ORDER BY id").fetchall()
    if not annonces:
        print("Aucune annonce en base : lancer d'abord python mission2_collecte.py")
        return 1
    annonces = annonces[:limite] if limite else annonces

    debut = time.monotonic()
    stats, erreur_espace = 0, None
    async with ClientVigie(config, journal=journal_requetes) as client:
        async with navigateur(client) as nav:
            print(f"Navigateur : {nav.description}\n\nCaptures de {len(annonces)} fiches :")
            reussies, echecs = await capturer_tout(nav, connexion, annonces, jour)
            print("\nEspace partenaire :")
            try:
                stats = await espace_partenaire(nav, client, connexion, config, jour)
            except Exception as erreur:
                erreur_espace = erreur
                journal.error("Espace partenaire : %s", erreur)
            captures.enregistrer_jetons(connexion, nav.relais.jetons, jour)
            refusees = nav.relais.refusees

    statuts = connexion.execute("SELECT statut, COUNT(*) FROM requetes WHERE rowid > ? GROUP BY statut "
                                "ORDER BY statut", (premiere_requete,)).fetchall()
    print(f"\n=== Mission 3 : {jour} ({time.monotonic() - debut:.0f} s)")
    print(f"  Captures réussies      {reussies} / {len(annonces)}"
          f" (dont {compter(connexion, 'SELECT COUNT(*) FROM captures WHERE jour = ? AND complete = 0', jour)}"
          f" incomplètes)")
    print(f"  Photos vues au rendu   {compter(connexion, 'SELECT COUNT(*) FROM photos WHERE source = ? AND dernier_jour = ?', 'rendu', jour)}")
    print(f"  Jetons d'API           {len(nav.relais.jetons)}")
    print(f"  Statistiques           {stats} lignes" + (f"  (ÉCHEC : {erreur_espace})" if erreur_espace else ""))
    print(f"  Requêtes envoyées      {sum(n for _, n in statuts)} "
          "(" + ", ".join(f"{n} × {s if s is not None else 'erreur réseau'}" for s, n in statuts) + ")")
    print(f"  Refusées (robots.txt)  {len(refusees)}" + (f" : {', '.join(refusees[:3])}…" if refusees else ""))
    if echecs:
        print(f"  Fiches en échec        {', '.join(echecs)}")
    connexion.close()
    return 0 if reussies and not erreur_espace else 1


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s : %(message)s")
    parser = argparse.ArgumentParser(description="Mission 3 : captures et espace partenaire")
    parser.add_argument("--limite", type=int, default=0, help="ne capturer que les N premières annonces")
    sys.exit(asyncio.run(principal(parser.parse_args().limite)))
