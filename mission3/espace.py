"""Espace partenaire : connexion dans le navigateur, puis rejeu direct de l'API interne.

1. Le navigateur remplit le formulaire de connexion (le jeton CSRF caché est envoyé avec).
2. Le tableau de bord charge ses chiffres par une requête JavaScript vers l'API interne :
   on observe cette requête (adresse et en-têtes), comme on le ferait dans les DevTools.
3. On la rejoue directement avec le client HTTP, qui détient déjà le cookie de session
   (les cookies passent par lui, voir navigateur.py). Pas besoin du navigateur pour les données.
"""
import json

from pydantic import BaseModel, Field, ValidationError
from playwright.async_api import TimeoutError as DelaiDepasse

# En-têtes que le client fixe lui-même : on ne les recopie pas de la requête observée.
ENTETES_NON_RECOPIES = {"user-agent", "cookie", "accept-encoding", "host", "content-length", "referer"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS statistiques (
    jour TEXT NOT NULL, annonce TEXT NOT NULL,
    vues INTEGER, clics INTEGER, ajouts_panier INTEGER, ventes INTEGER,
    genere_le TEXT,                       -- horodatage donné par l'API
    PRIMARY KEY (jour, annonce)
)"""


class ConnexionRefusee(Exception):
    """Identifiant ou mot de passe refusé par l'espace partenaire."""


class StatistiqueAnnonce(BaseModel):
    annonce: str = Field(min_length=1)
    vues: int = Field(ge=0)
    clics: int = Field(ge=0)
    ajouts_panier: int = Field(ge=0)
    ventes: int = Field(ge=0)


async def se_connecter(contexte, site, identifiant, mot_de_passe):
    """Connexion par le formulaire. Rend la requête d'API observée sur le tableau de bord."""
    page = await contexte.new_page()
    try:
        await page.goto(f"{site}/espace/connexion")
        await page.fill("#identifiant", identifiant)
        await page.fill("#mot_de_passe", mot_de_passe)
        try:
            async with page.expect_request(lambda r: "/espace/api/" in r.url, timeout=30_000) as observee:
                await page.click("#form-connexion button[type=submit]")
        except DelaiDepasse:
            if await page.locator(".erreur").count():
                raise ConnexionRefusee(f"identifiants refusés pour {identifiant}") from None
            raise
        requete = await observee.value
        return {"url": requete.url, "methode": requete.method,
                "entetes": {cle: valeur for cle, valeur in (await requete.all_headers()).items()
                            if cle.lower() not in ENTETES_NON_RECOPIES and not cle.startswith(":")}}
    finally:
        await page.close()


async def rejouer_api(client, requete):
    """Rejoue la requête observée avec le client HTTP (sans navigateur) et rend le JSON."""
    reponse = await client.requete(requete["methode"], requete["url"], headers=requete["entetes"])
    reponse.raise_for_status()
    return reponse.json()


def enregistrer_statistiques(connexion, donnees, jour):
    """Valide chaque ligne (Pydantic) et l'enregistre ; rend (enregistrées, rejetées)."""
    enregistrees, rejetees = 0, []
    for ligne in donnees.get("annonces", []):
        try:
            s = StatistiqueAnnonce(**ligne)
        except ValidationError as erreur:
            rejetees.append((ligne, str(erreur)))
            continue
        connexion.execute(
            "INSERT OR REPLACE INTO statistiques (jour, annonce, vues, clics, ajouts_panier, ventes, genere_le) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (jour, s.annonce, s.vues, s.clics, s.ajouts_panier, s.ventes, donnees.get("genere_le")))
        enregistrees += 1
    connexion.commit()
    return enregistrees, [json.dumps(l, ensure_ascii=False) for l, _ in rejetees]
