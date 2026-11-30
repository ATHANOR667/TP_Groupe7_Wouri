"""Téléchargeur d'images asynchrone (asyncio + httpx2), par le client de la mission 1.

Pour chaque image :
  1. If-None-Match avec l'ETag déjà connu : si l'image n'a pas changé, le serveur répond 304, rien n'est retéléchargé ;
  2. avant d'écrire : le type annoncé doit être une image, la taille annoncée raisonnable ;
  3. écriture par blocs dans un fichier .part (jamais tout le fichier en mémoire), SHA-256 calculé au fil de l'eau ;
  4. les premiers octets doivent être ceux d'une image (un HTML déguisé en image/jpeg est refusé) ;
  5. le .part devient le fichier final seulement s'il est complet : une coupure ne laisse pas de fichier tronqué,
     et la prochaine exécution reprend là où on s'est arrêté (images en échec retentées, les autres en 304).
"""
import asyncio
import hashlib
import logging
import os
from datetime import datetime

from mission4.empreintes import dhash, lire_exif

TAILLE_MAX = 10 * 1024 * 1024            # 10 Mo : au-delà, ce n'est pas une photo d'annonce
TYPES_ACCEPTES = {"image/jpeg", "image/png", "image/webp", "image/gif"}
SIGNATURES = (b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n", b"GIF87a", b"GIF89a")     # + WebP : RIFF....WEBP
BLOC = 64 * 1024

journal = logging.getLogger("vigie.images")

SCHEMA = """
CREATE TABLE IF NOT EXISTS images (
    url TEXT PRIMARY KEY,
    source TEXT NOT NULL,                 -- wouri ou commons
    annonce TEXT,                         -- annonce concernée (photos Wouri)
    chemin TEXT, type TEXT, octets INTEGER, etag TEXT,
    sha256 TEXT, dhash TEXT,              -- empreinte exacte, empreinte perceptuelle
    largeur_px INTEGER, hauteur_px INTEGER,
    marque TEXT, modele TEXT, date_prise TEXT, latitude REAL, longitude REAL,   -- EXIF
    nb_champs_exif INTEGER,
    statut TEXT NOT NULL,                 -- telechargee, inchangee (304), refusee, erreur
    detail TEXT,                          -- raison d'un refus ou d'une erreur
    premier_jour TEXT, dernier_jour TEXT NOT NULL, verifiee_le TEXT NOT NULL
)"""


class Refus(Exception):
    """Ce qui a été reçu n'est pas une image acceptable."""


def est_une_image(debut):
    return debut.startswith(SIGNATURES) or (debut[:4] == b"RIFF" and debut[8:12] == b"WEBP")


class Telechargeur:
    def __init__(self, client, connexion, jour, simultanes=4):
        self.client = client
        self.connexion = connexion
        self.jour = jour
        self.simultanes = simultanes             # tâches en parallèle ; le client borne ensuite par source
        connexion.execute(SCHEMA)

    async def tout_telecharger(self, images):
        """images : liste de dicts {url, chemin (Path), source, annonce}. Rend la liste des résultats."""
        file = asyncio.Queue()
        for image in images:
            file.put_nowait(image)
        resultats = []

        async def ouvrier():
            while not file.empty():
                resultats.append(await self.telecharger(file.get_nowait()))

        await asyncio.gather(*(ouvrier() for _ in range(self.simultanes)))
        return resultats

    async def telecharger(self, image):
        url, cible = image["url"], image["chemin"]
        connue = self.connexion.execute("SELECT etag, statut FROM images WHERE url = ?", (url,)).fetchone()
        entetes = {}
        if connue and connue[0] and connue[1] in ("telechargee", "inchangee") and cible.exists():
            entetes["If-None-Match"] = connue[0]
        try:
            async with self.client.flux(url, headers=entetes) as reponse:
                if reponse.status_code == 304:
                    return self._noter(image, "inchangee")
                if reponse.status_code != 200:
                    return self._noter(image, "erreur", detail=f"statut {reponse.status_code}")
                type_ = reponse.headers.get("Content-Type", "").split(";")[0].strip().lower()
                if type_ not in TYPES_ACCEPTES:
                    raise Refus(f"type annoncé {type_ or 'absent'}")
                annoncee = reponse.headers.get("Content-Length")
                if annoncee and int(annoncee) > TAILLE_MAX:
                    raise Refus(f"taille annoncée {int(annoncee)} octets > {TAILLE_MAX}")
                sha256, octets = await self._ecrire(reponse, cible)
                etag = reponse.headers.get("ETag")
        except Refus as refus:
            return self._noter(image, "refusee", detail=str(refus))
        except Exception as erreur:              # réseau, adresse interdite… : l'image sera retentée la prochaine fois
            return self._noter(image, "erreur", detail=f"{type(erreur).__name__} : {erreur}")

        try:
            exif = await asyncio.to_thread(lire_exif, cible)
            empreinte = await asyncio.to_thread(dhash, cible)
        except Exception as erreur:              # Pillow ne sait pas la lire : ce n'est pas une image valable
            cible.unlink(missing_ok=True)
            return self._noter(image, "refusee", detail=f"illisible par Pillow : {erreur}")
        if image.get("largeur_max") and exif["largeur_px"] > image["largeur_max"]:
            cible.unlink(missing_ok=True)       # ex. miniature Commons : au plus 800 px de large
            return self._noter(image, "refusee", detail=f"{exif['largeur_px']} px de large > {image['largeur_max']}")
        return self._noter(image, "telechargee", type_=type_, octets=octets, etag=etag, sha256=sha256,
                           dhash=empreinte, exif=exif)

    async def _ecrire(self, reponse, cible):
        """Écrit le corps par blocs dans cible.part, puis le renomme : rend (sha256, octets)."""
        cible.parent.mkdir(parents=True, exist_ok=True)
        partiel = cible.with_name(cible.name + ".part")
        empreinte, octets, debut = hashlib.sha256(), 0, b""
        try:
            with open(partiel, "wb") as fichier:
                async for morceau in reponse.aiter_bytes(BLOC):
                    if len(debut) < 16:
                        debut += morceau[:16]
                        if len(debut) >= 12 and not est_une_image(debut):
                            raise Refus("le contenu n'est pas une image (signature inconnue)")
                    octets += len(morceau)
                    if octets > TAILLE_MAX:
                        raise Refus(f"plus de {TAILLE_MAX} octets reçus")
                    empreinte.update(morceau)
                    fichier.write(morceau)
            if not est_une_image(debut):
                raise Refus("le contenu n'est pas une image (signature inconnue)")
            os.replace(partiel, cible)          # le fichier n'apparaît que complet
        finally:
            partiel.unlink(missing_ok=True)
        return empreinte.hexdigest(), octets

    def _noter(self, image, statut, detail=None, type_=None, octets=None, etag=None, sha256=None, dhash=None,
               exif=None):
        url, maintenant = image["url"], datetime.now().isoformat(timespec="seconds")
        if statut in ("inchangee", "erreur", "refusee") and self.connexion.execute(
                "SELECT 1 FROM images WHERE url = ?", (url,)).fetchone():
            # On garde ce qu'on sait déjà de l'image (empreintes, EXIF) ; seuls le statut et les dates changent.
            self.connexion.execute(
                "UPDATE images SET statut = ?, detail = ?, dernier_jour = ?, verifiee_le = ? WHERE url = ?",
                (statut, detail, self.jour, maintenant, url))
        else:
            exif = exif or {}
            self.connexion.execute(
                "INSERT INTO images (url, source, annonce, chemin, type, octets, etag, sha256, dhash, largeur_px, "
                "hauteur_px, marque, modele, date_prise, latitude, longitude, nb_champs_exif, statut, detail, "
                "premier_jour, dernier_jour, verifiee_le) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT (url) DO UPDATE SET chemin = excluded.chemin, type = excluded.type, "
                "octets = excluded.octets, etag = excluded.etag, sha256 = excluded.sha256, dhash = excluded.dhash, "
                "largeur_px = excluded.largeur_px, hauteur_px = excluded.hauteur_px, marque = excluded.marque, "
                "modele = excluded.modele, date_prise = excluded.date_prise, latitude = excluded.latitude, "
                "longitude = excluded.longitude, nb_champs_exif = excluded.nb_champs_exif, statut = excluded.statut, "
                "detail = excluded.detail, dernier_jour = excluded.dernier_jour, verifiee_le = excluded.verifiee_le",
                (url, image["source"], image.get("annonce"), str(image["chemin"]), type_, octets, etag, sha256, dhash,
                 exif.get("largeur_px"), exif.get("hauteur_px"), exif.get("marque"), exif.get("modele"),
                 exif.get("date_prise"), exif.get("latitude"), exif.get("longitude"), exif.get("nb_champs"),
                 statut, detail, self.jour, self.jour, maintenant))
        self.connexion.commit()
        if statut in ("refusee", "erreur"):
            journal.warning("%s %s : %s", statut.upper(), url, detail)
        return {"url": url, "source": image["source"], "statut": statut, "octets": octets or 0, "detail": detail,
                "description": (exif or {}).get("description")}
