"""Volet Cybersécurité : analyse du journal du 14 novembre et détection de robot."""
from collections import defaultdict
from datetime import datetime
import re
from urllib.parse import urlsplit

import httpx2

from commun.config import charger_config
from commun.robots import ReglesRobots

MOTIF_LOG = re.compile(
    r'^(?P<ip>\S+)\s+\S+\s+\S+\s+\[(?P<date>[^\]]+)\]\s+'
    r'"(?P<methode>\S+)\s+(?P<url>\S+)\s+\S+"\s+'
    r'(?P<statut>\d{3})\s+(?P<octets>\S+)\s+"(?P<referer>[^"]*)"\s+"(?P<ua>[^"]*)"'
)

MOTIF_IMAGE = re.compile(r"(\.(?:jpg|jpeg|png|webp|gif|svg)(?:\?.*)?$|^/images/)", re.IGNORECASE)


def parser_ligne_log(ligne):
    """Parse une ligne au format Combined Log et retourne un dictionnaire structuré."""
    m = MOTIF_LOG.match(ligne.strip())
    if not m:
        return None
    donnees = m.groupdict()
    donnees["horodatage"] = datetime.strptime(donnees["date"], "%d/%b/%Y:%H:%M:%S %z")
    donnees["statut"] = int(donnees["statut"])
    donnees["octets"] = 0 if donnees["octets"] == "-" else int(donnees["octets"])
    donnees["chemin"] = urlsplit(donnees["url"]).path
    return donnees


def telecharger_journal_14_novembre(config=None):
    """Récupère le journal du 14 novembre via HTTP depuis l'espace partenaire."""
    cfg = config or charger_config()
    with httpx2.Client(
        base_url=cfg.wouri_url,
        follow_redirects=True,
        headers={"User-Agent": cfg.ua_wouri},
    ) as client:
        page_login = client.get("/espace/connexion")
        page_login.raise_for_status()
        csrf = re.search(r'name="(csrf[^"]*)"\s+value="([^"]+)"', page_login.text)
        donnees = {
            "identifiant": cfg.groupe,
            "mot_de_passe": cfg.mot_de_passe,
        }
        if csrf:
            donnees[csrf.group(1)] = csrf.group(2)
        client.post("/espace/connexion", data=donnees).raise_for_status()

        reponse_log = client.get("/espace/journaux/acces-2026-11-14.log")
        reponse_log.raise_for_status()
        return reponse_log.text


def _debit_max_par_minute(horodatages):
    """Calcule le nombre maximal de requêtes sur une fenêtre glissante de 60 secondes."""
    if not horodatages:
        return 0
    tries = sorted(horodatages)
    max_req = 1
    debut = 0
    for fin in range(len(tries)):
        while (tries[fin] - tries[debut]).total_seconds() >= 60:
            debut += 1
        max_req = max(max_req, fin - debut + 1)
    return max_req


def analyser_journal(contenu_log, texte_robots=None):
    """Analyse toutes les requêtes du journal regroupées par (IP, User-Agent)."""
    groupes = defaultdict(list)

    for ligne in contenu_log.splitlines():
        entree = parser_ligne_log(ligne)
        if entree:
            groupes[(entree["ip"], entree["ua"])].append(entree)

    resultats = []
    for (ip, ua), requetes in groupes.items():
        nb_req = len(requetes)
        nb_images = sum(1 for r in requetes if MOTIF_IMAGE.search(r["chemin"]))
        part_images = round((nb_images / nb_req) * 100, 2) if nb_req else 0.0
        debit_max = _debit_max_par_minute([r["horodatage"] for r in requetes])

        if texte_robots:
            regles = ReglesRobots(texte_robots, ua)
            nb_interdites = sum(1 for r in requetes if not regles.autorise(r["chemin"]))
        else:
            nb_interdites = sum(
                1
                for r in requetes
                if r["chemin"].startswith("/recherche") or r["chemin"].startswith("/images/originaux/")
            )

        resultats.append(
            {
                "ip": ip,
                "user_agent": ua,
                "nb_requetes": nb_req,
                "debit_max_minute": debit_max,
                "nb_images": nb_images,
                "part_images_pct": part_images,
                "nb_interdites_robots": nb_interdites,
            }
        )

    return sorted(resultats, key=lambda x: x["nb_requetes"], reverse=True)


def detecter_robots_malveillants(stats_clients):
    """Signale uniquement le robot aspirateur fautif (sans aucun faux positif humain).

    Un visiteur humain navigue essentiellement sur des pages HTML (< 50 % d'images)
    et ne viole pas systématiquement les chemins interdits dans robots.txt.
    Un robot aspirateur d'images cumule un fort débit (> 120 req/min), une part
    massive d'images (> 80 %) et des accès répétés aux chemins Disallow.
    """
    suspects = []
    for client in stats_clients:
        if (
            client["debit_max_minute"] > 120
            and client["part_images_pct"] > 80.0
            and client["nb_interdites_robots"] >= 2
        ):
            suspects.append(client)
    return suspects
