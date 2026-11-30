"""Gestionnaire de téléchargement Scrapy qui confie chaque requête au client de la mission 1.

Scrapy décide QUOI visiter (spider) et QUOI faire des données (pipelines) ;
ClientVigie décide COMMENT demander : User-Agent, robots.txt, Crawl-delay, Retry-After, table requetes.
C'est le même mécanisme que scrapy-playwright : on remplace le « moteur » de téléchargement de Scrapy.

Réglages facultatifs (utiles aux tests) :
    VIGIE_CONFIG          objet Config (sinon lu dans le .env)
    VIGIE_BASE            chemin de la base SQLite (sinon donnees/vigie.sqlite)
    VIGIE_CLIENT_OPTIONS  arguments supplémentaires pour ClientVigie (transport, horloge, dormir)
"""
from scrapy.core.downloader.handlers.base import BaseDownloadHandler
from scrapy.exceptions import IgnoreRequest
from scrapy.http import Headers
from scrapy.responsetypes import responsetypes

from commun.base import BASE, ouvrir_base
from commun.client import ClientVigie, SourceInconnue
from commun.config import charger_config
from commun.journal import JournalRequetes
from commun.robots import AdresseInterdite, RobotsIndisponible

# En-têtes de requête que le client gère lui-même (User-Agent par source, compression).
ENTETES_GERES_PAR_LE_CLIENT = {b"user-agent", b"accept-encoding"}
# En-têtes de réponse devenus faux : httpx2 a déjà décompressé le corps.
ENTETES_DE_TRANSPORT = {"content-encoding", "content-length", "transfer-encoding"}


class GestionnaireVigie(BaseDownloadHandler):
    def __init__(self, crawler):
        super().__init__(crawler)
        reglages = crawler.settings
        self.connexion = ouvrir_base(reglages.get("VIGIE_BASE") or BASE)
        self.client = ClientVigie(reglages.get("VIGIE_CONFIG") or charger_config(),
                                  journal=JournalRequetes(self.connexion),
                                  **(reglages.get("VIGIE_CLIENT_OPTIONS") or {}))

    async def download_request(self, request):
        entetes = {cle.decode(): b", ".join(valeurs).decode("latin-1")
                   for cle, valeurs in request.headers.items()
                   if cle.lower() not in ENTETES_GERES_PAR_LE_CLIENT}
        try:
            reponse = await self.client.requete(request.method, request.url, headers=entetes,
                                                content=request.body or None)
        except (AdresseInterdite, SourceInconnue, RobotsIndisponible) as refus:
            raise IgnoreRequest(str(refus)) from refus       # Scrapy l'ignore et le compte dans ses stats

        brutes = {}
        for cle, valeur in reponse.headers.multi_items():
            if cle.lower() not in ENTETES_DE_TRANSPORT:
                brutes.setdefault(cle, []).append(valeur)
        entetes_reponse = Headers(brutes)
        url = str(reponse.url)                                 # adresse finale, après redirections vérifiées
        classe = responsetypes.from_args(headers=entetes_reponse, url=url, body=reponse.content)
        return classe(url=url, status=reponse.status_code, headers=entetes_reponse, body=reponse.content,
                      request=request, protocol=reponse.http_version)

    async def close(self):
        await self.client.__aexit__(None, None, None)
        self.connexion.close()
