"""Rythme des requêtes, source par source.

Un Limiteur garantit trois choses pour une source :
  1. pas plus de N requêtes en même temps (1 pour Wouri, 3 pour Commons) ;
  2. un délai minimal entre deux départs (le Crawl-delay de Wouri) ;
  3. une pause imposée après un 429 ou un 503 (Retry-After, ou 5 s minimum).

L'horloge et la fonction d'attente sont remplaçables : les tests simulent le temps
au lieu d'attendre vraiment.
"""
import asyncio
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

ATTENTE_MINIMALE = 5.0          # sujet : au moins 5 s après un 429/503 sans Retry-After


def delai_reprise(retry_after, essai):
    """Secondes à attendre après un 429 ou un 503.

    - Retry-After en secondes ("2") ou en date HTTP ("Wed, 02 Dec 2026 10:00:00 GMT") : on le respecte ;
    - absent ou illisible : 5 s, puis 10 s, 20 s… (le délai double à chaque essai).
    """
    if retry_after:
        valeur = retry_after.strip()
        if valeur.isdigit():
            return float(valeur)
        try:
            date = parsedate_to_datetime(valeur)
            return max(0.0, (date - datetime.now(timezone.utc)).total_seconds())
        except (TypeError, ValueError):
            pass
    return ATTENTE_MINIMALE * 2 ** (essai - 1)


class Limiteur:
    def __init__(self, simultanees, delai=0.0, horloge=time.monotonic, dormir=asyncio.sleep):
        self.delai = delai                              # secondes minimum entre deux départs
        self._places = asyncio.Semaphore(simultanees)   # requêtes en cours au maximum
        self._tour = asyncio.Lock()                     # un seul départ calculé à la fois
        self._prochain_depart = 0.0                     # instant à partir duquel on peut partir
        self._horloge = horloge
        self._dormir = dormir

    async def __aenter__(self):
        await self._places.acquire()
        try:
            async with self._tour:
                # Boucle : si une pause est imposée pendant qu'on attend, on la respecte aussi.
                while (attente := self._prochain_depart - self._horloge()) > 0:
                    await self._dormir(attente)
                self._prochain_depart = self._horloge() + self.delai
        except BaseException:
            self._places.release()
            raise
        return self

    async def __aexit__(self, *exc):
        self._places.release()

    def suspendre(self, secondes):
        """Aucune requête de cette source ne partira avant `secondes` (appelé après un 429/503)."""
        self._prochain_depart = max(self._prochain_depart, self._horloge() + secondes)
