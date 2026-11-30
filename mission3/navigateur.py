"""Navigateur Chromium (Playwright) dont chaque requête passe par le client de la mission 1.

Playwright intercepte toutes les requêtes du navigateur (page, CSS, JavaScript, API, images).
Chacune est confiée à ClientVigie, puis la réponse est rendue au navigateur :
User-Agent, robots.txt, Crawl-delay, Retry-After et table requetes s'appliquent donc aussi ici.

Les cookies sont gardés par le client (et non par le navigateur) : après une connexion faite dans
le navigateur, le client HTTP est déjà authentifié pour rejouer l'API interne.

Redirections : c'est le client qui les suit (en vérifiant chaque adresse avec robots.txt), et le
navigateur reçoit la page finale. Si on rendait la redirection au navigateur, Playwright
n'intercepterait PAS la requête suivante : elle partirait sans passer par le client.
Conséquence acceptée : après un formulaire, la barre d'adresse garde l'adresse du formulaire.

Fenêtre et facteur d'échelle fixes : les captures sont comparables d'un jour à l'autre.
Facteur 2 : le texte est deux fois plus net, ce qui aide l'OCR de la mission 5.
"""
import json
import logging
from contextlib import asynccontextmanager
from types import SimpleNamespace

from playwright.async_api import async_playwright

from commun.client import SourceInconnue
from commun.robots import AdresseInterdite, RobotsIndisponible

FENETRE = {"width": 1280, "height": 900}
ECHELLE = 2

journal = logging.getLogger("vigie.navigateur")

# En-têtes de requête gérés par le client (User-Agent par source, cookies, compression).
ENTETES_GERES_PAR_LE_CLIENT = {"user-agent", "cookie", "accept-encoding", "host", "content-length"}
# En-têtes de réponse devenus faux : le client a déjà décompressé le corps.
ENTETES_DE_TRANSPORT = {"content-encoding", "content-length", "transfer-encoding"}


class Relais:
    """Reçoit chaque requête interceptée et la fait passer par ClientVigie."""

    def __init__(self, client):
        self.client = client
        self.refusees = []                         # adresses bloquées (robots.txt, source inconnue)
        self.jetons = []                           # (adresse, jeton) trouvés dans les réponses JSON

    async def __call__(self, route, request):
        entetes = {cle: valeur for cle, valeur in (await request.all_headers()).items()
                   if cle.lower() not in ENTETES_GERES_PAR_LE_CLIENT and not cle.startswith(":")}
        try:
            reponse = await self.client.requete(request.method, request.url,
                                                headers=entetes, content=request.post_data_buffer)
        except (AdresseInterdite, SourceInconnue, RobotsIndisponible):
            self.refusees.append(request.url)
            await route.abort("blockedbyclient")       # la requête ne part jamais
            return
        except Exception as erreur:                    # erreur réseau définitive (déjà notée dans requetes)
            journal.warning("Échec de %s : %s", request.url, erreur)
            await route.abort("failed")
            return
        self._chercher_jeton(request.url, reponse)
        await route.fulfill(
            status=reponse.status_code,
            headers={cle: valeur for cle, valeur in reponse.headers.items() if cle.lower() not in ENTETES_DE_TRANSPORT},
            body=reponse.content,
        )


    def _chercher_jeton(self, url, reponse):
        """Les API du site (galerie, tableau de bord) renvoient un champ « controle » : on le garde."""
        if "json" not in reponse.headers.get("content-type", ""):
            return
        try:
            donnees = json.loads(reponse.content)
        except ValueError:
            return
        if isinstance(donnees, dict) and isinstance(donnees.get("controle"), str):
            self.jetons.append((url, donnees["controle"]))


@asynccontextmanager
async def navigateur(client):
    """Ouvre Chromium sans fenêtre visible ; rend un objet avec .contexte, .relais et .description."""
    async with async_playwright() as playwright:
        chromium = await playwright.chromium.launch()
        contexte = await chromium.new_context(
            viewport=FENETRE, device_scale_factor=ECHELLE,
            user_agent=client.user_agents["wouri"],      # ce que voit le JavaScript (navigator.userAgent)
            locale="fr-FR", timezone_id="Africa/Douala",
            service_workers="block",                     # sinon certaines requêtes échapperaient au relais
        )
        relais = Relais(client)
        await contexte.route("**/*", relais)
        description = f"chromium {chromium.version} {FENETRE['width']}x{FENETRE['height']} x{ECHELLE}"
        try:
            yield SimpleNamespace(contexte=contexte, relais=relais, description=description)
        finally:
            await contexte.close()
            await chromium.close()
