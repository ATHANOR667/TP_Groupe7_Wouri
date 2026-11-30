"""Client HTTP unique de la Vigie : toutes les requêtes vers Wouri et Commons passent par ici.

Pour chaque requête, dans cet ordre :
  1. reconnaître la source d'après l'adresse (Wouri, Commons, sinon refus) ;
  2. Wouri : lire le robots.txt avant la toute première requête, puis refuser les adresses interdites ;
  3. attendre son tour (Limiteur : requêtes simultanées, Crawl-delay, pause après 429/503) ;
  4. envoyer la requête avec le User-Agent de la source ;
  5. 429 ou 503 : suspendre la source le temps indiqué, puis réessayer ;
  6. redirection : la nouvelle adresse repasse par les étapes 1 à 5 (une redirection ne contourne pas robots.txt).

Utilisation :
    async with ClientVigie(charger_config()) as client:
        reponse = await client.get("http://127.0.0.1:8000/annonces/")
        async with client.flux(url_image) as reponse:          # gros fichier : lu par morceaux
            async for morceau in reponse.aiter_bytes():
                ...
"""
import asyncio
import time
from contextlib import asynccontextmanager

import httpx2

from commun.limites import Limiteur, delai_reprise
from commun.robots import ReglesRobots

WOURI, COMMONS = "wouri", "commons"
# API, fichiers et miniatures (servies depuis thumb.wikimedia.org depuis 2026)
HOTES_COMMONS = ("commons.wikimedia.org", "upload.wikimedia.org", "thumb.wikimedia.org")
SIMULTANEES = {WOURI: 1, COMMONS: 3}        # sujet : au plus 3 requêtes simultanées pour Commons
ESSAIS_MAX = 4                              # 1 essai + 3 reprises après 429/503 ou erreur réseau
REDIRECTIONS_MAX = 5
A_REESSAYER = (429, 503)


class SourceInconnue(Exception):
    """La Vigie ne parle qu'à deux sources : Wouri et Wikimedia Commons."""


class ClientVigie:
    def __init__(self, config, journal=None, transport=None, horloge=time.monotonic, dormir=asyncio.sleep):
        self.config = config
        self.journal = journal                  # fonction appelée après chaque réponse (table requetes)
        self.user_agents = {WOURI: config.ua_wouri, COMMONS: config.ua_commons}
        self.limiteurs = {source: Limiteur(n, horloge=horloge, dormir=dormir)
                          for source, n in SIMULTANEES.items()}
        self._dormir = dormir
        self._hote_wouri = httpx2.URL(config.wouri_url).netloc
        self._robots = None
        self._verrou_robots = asyncio.Lock()
        # follow_redirects=False : on suit les redirections nous-mêmes, pour les vérifier (étape 6).
        self._http = httpx2.AsyncClient(transport=transport, timeout=30.0, follow_redirects=False)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        await self._http.aclose()

    # ------------------------------------------------------------------ API publique
    async def get(self, url, **options):
        return await self.requete("GET", url, **options)

    async def post(self, url, **options):
        return await self.requete("POST", url, **options)

    async def requete(self, methode, url, **options):
        for _ in range(REDIRECTIONS_MAX + 1):
            reponse = await self._envoyer(methode, str(url), **options)
            if not reponse.is_redirect:
                return reponse
            url = reponse.url.join(reponse.headers["Location"])
            if reponse.status_code in (301, 302, 303) and methode != "HEAD":
                # Comme un navigateur : après un formulaire, la page suivante se demande en GET.
                methode = "GET"
                options = {k: v for k, v in options.items() if k not in ("data", "json", "content", "files")}
        raise httpx2.TooManyRedirects(f"plus de {REDIRECTIONS_MAX} redirections", request=reponse.request)

    @asynccontextmanager
    async def flux(self, url, headers=None):
        """GET dont le corps est lu par morceaux (mission 4 : images), mêmes règles que requete().

        Les en-têtes (statut, type, taille annoncée) sont disponibles avant de lire le corps : on peut
        refuser un fichier sans le télécharger. Les redirections ne sont pas suivies.
        """
        url = str(url)
        source = self.source(url)
        if source == WOURI:
            (await self._regles_wouri()).verifier(url)
        limiteur = self.limiteurs[source]
        entetes = {**(headers or {}), "User-Agent": self.user_agents[source]}
        for essai in range(1, ESSAIS_MAX + 1):
            async with limiteur:
                requete = self._http.build_request("GET", url, headers=entetes)
                debut = time.perf_counter()
                try:
                    reponse = await self._http.send(requete, stream=True)
                except httpx2.TransportError:
                    self._noter(source, url, None, 0, debut)
                    if essai == ESSAIS_MAX:
                        raise
                    limiteur.suspendre(delai_reprise(None, essai))
                    continue
                if reponse.status_code in A_REESSAYER and essai < ESSAIS_MAX:
                    await reponse.aclose()
                    self._noter(source, url, reponse.status_code, 0, debut)
                    limiteur.suspendre(delai_reprise(reponse.headers.get("Retry-After"), essai))
                    continue
                try:
                    yield reponse
                finally:
                    await reponse.aclose()
                    self._noter(source, url, reponse.status_code, self._octets_recus(reponse), debut)
                return

    # ------------------------------------------------------------------ étapes internes
    def source(self, url):
        hote = httpx2.URL(url).netloc
        if hote == self._hote_wouri:
            return WOURI
        if hote.decode() in HOTES_COMMONS:
            return COMMONS
        raise SourceInconnue(f"adresse hors des deux sources de la Vigie : {url}")

    async def _regles_wouri(self):
        """Télécharge le robots.txt une seule fois, avant toute autre requête vers Wouri."""
        async with self._verrou_robots:
            if self._robots is None:
                url = f"{self.config.wouri_url}/robots.txt"
                reponse = await self._une_requete(WOURI, "GET", url)
                self._robots = ReglesRobots.depuis_reponse(reponse.status_code, reponse.text,
                                                           self.user_agents[WOURI])
                self.limiteurs[WOURI].delai = self._robots.crawl_delay
        return self._robots

    async def _envoyer(self, methode, url, **options):
        source = self.source(url)
        if source == WOURI:
            (await self._regles_wouri()).verifier(url)      # AdresseInterdite : la requête ne part pas
        return await self._une_requete(source, methode, url, **options)

    async def _une_requete(self, source, methode, url, **options):
        """Une requête, avec reprise après 429/503 ou erreur réseau temporaire."""
        limiteur = self.limiteurs[source]
        entetes = {**options.pop("headers", {}), "User-Agent": self.user_agents[source]}
        for essai in range(1, ESSAIS_MAX + 1):
            async with limiteur:
                requete = self._http.build_request(methode, url, headers=entetes, **options)
                debut = time.perf_counter()
                try:
                    reponse = await self._http.send(requete)
                except httpx2.TransportError:
                    self._noter(source, str(requete.url), None, 0, debut)
                    if essai == ESSAIS_MAX:
                        raise
                    limiteur.suspendre(delai_reprise(None, essai))
                    continue
            # adresse exacte, paramètres compris
            self._noter(source, str(requete.url), reponse.status_code, len(reponse.content), debut)
            if reponse.status_code not in A_REESSAYER or essai == ESSAIS_MAX:
                return reponse
            limiteur.suspendre(delai_reprise(reponse.headers.get("Retry-After"), essai))
        return reponse

    @staticmethod
    def _octets_recus(reponse):
        """Octets du corps effectivement reçus (0 si on a refusé le fichier sans le lire)."""
        if reponse.num_bytes_downloaded:
            return reponse.num_bytes_downloaded
        try:
            return len(reponse.content)          # corps déjà en mémoire (cas des tests sans réseau)
        except httpx2.ResponseNotRead:
            return 0

    def _noter(self, source, url, statut, octets, debut):
        """Une ligne dans la table requetes ; statut=None pour une erreur réseau (pas de réponse)."""
        if self.journal is not None:
            self.journal(source=source, url=url, statut=statut, octets=octets,
                         duree_ms=round((time.perf_counter() - debut) * 1000))
