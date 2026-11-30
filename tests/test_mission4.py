"""Mission 4 sans le site ni Internet : téléchargeur, empreintes, EXIF, Commons."""
import asyncio
import hashlib
import io
import sqlite3

import httpx2
import pytest
from PIL import ExifTags, Image, ImageDraw

from commun.client import ClientVigie
from commun.journal import JournalRequetes
from mission4 import commons
from mission4.empreintes import dhash, distance, lire_exif
from mission4.telechargeur import Telechargeur
from tests.test_client import CONFIG, ROBOTS, SITE, TempsSimule


def photo(couleur="navy", gps=None, largeur=400, description="controle=0123456789abcdef"):
    """Un JPEG avec un dessin (pour l'empreinte) et un EXIF (appareil, date, GPS éventuel)."""
    image = Image.new("RGB", (largeur, largeur * 3 // 4), "white")
    dessin = ImageDraw.Draw(image)
    dessin.rectangle([largeur // 5, largeur // 8, largeur // 2, largeur // 2], fill=couleur)
    dessin.ellipse([largeur // 2, largeur // 4, largeur * 9 // 10, largeur * 2 // 3], fill="orange")
    exif = Image.Exif()
    exif[ExifTags.Base.ImageDescription] = description
    exif[ExifTags.Base.Make] = "Tecno"
    exif[ExifTags.Base.Model] = "Camon 30"
    exif[ExifTags.Base.DateTime] = "2026:10:03 14:22:10"
    if gps:
        ifd = exif.get_ifd(ExifTags.IFD.GPSInfo)
        ifd[ExifTags.GPS.GPSLatitudeRef], ifd[ExifTags.GPS.GPSLatitude] = "N", gps[0]
        ifd[ExifTags.GPS.GPSLongitudeRef], ifd[ExifTags.GPS.GPSLongitude] = "E", gps[1]
    tampon = io.BytesIO()
    image.save(tampon, "JPEG", quality=90, exif=exif)
    return tampon.getvalue()


JPEG = photo(gps=((4.0, 3.0, 0.0), (9.0, 42.0, 36.0)))     # Douala : 4° 03' N, 9° 42' 36" E
ETAG = '"' + hashlib.sha1(JPEG).hexdigest()[:20] + '"'


class FluxSurveille(httpx2.AsyncByteStream):
    """Corps envoyé « comme sur le réseau », morceau par morceau ; on sait s'il a été lu."""

    def __init__(self, morceaux):
        self.morceaux, self.lu = morceaux, False

    async def __aiter__(self):
        self.lu = True
        for morceau in self.morceaux:
            yield morceau


ENORME = FluxSurveille([b"\xff\xd8\xff" + b"0" * 1000] * 3)


class FauxSite:
    def __init__(self):
        self.demandes = []

    def __call__(self, requete):
        chemin = requete.url.path
        self.demandes.append((chemin, requete.headers.get("If-None-Match")))
        if chemin == "/robots.txt":
            return httpx2.Response(200, text=ROBOTS)
        if chemin == "/images/a/p1-1200.jpg":
            if requete.headers.get("If-None-Match") == ETAG:
                return httpx2.Response(304, headers={"ETag": ETAG})
            return httpx2.Response(200, content=JPEG, headers={"Content-Type": "image/jpeg", "ETag": ETAG})
        if chemin == "/images/a/page.jpg":           # une page HTML qui se dit… HTML
            return httpx2.Response(200, html="<html>erreur</html>")
        if chemin == "/images/a/deguisee.jpg":       # une page HTML qui se dit image/jpeg
            return httpx2.Response(200, content=b"<!DOCTYPE html><html>" + b"x" * 200,
                                   headers={"Content-Type": "image/jpeg"})
        if chemin == "/images/a/enorme.jpg":
            return httpx2.Response(200, stream=ENORME,
                                   headers={"Content-Type": "image/jpeg", "Content-Length": str(50 * 1024 * 1024)})
        if chemin == "/images/a/lent.jpg":
            return httpx2.Response(503, headers={"Retry-After": "3"}) if len(self.demandes) < 4 else \
                httpx2.Response(200, content=JPEG, headers={"Content-Type": "image/jpeg"})
        return httpx2.Response(404)

    def chemins(self):
        return [c for c, _ in self.demandes]


def lancer(scenario, site=None):
    site, temps = site or FauxSite(), TempsSimule()
    connexion = sqlite3.connect(":memory:")

    async def principal():
        async with ClientVigie(CONFIG, journal=JournalRequetes(connexion), transport=httpx2.MockTransport(site),
                               horloge=temps.horloge, dormir=temps.dormir) as client:
            return await scenario(client, connexion)

    return asyncio.run(principal()), site, connexion


def image(tmp_path, nom):
    return {"url": f"{SITE}/images/a/{nom}", "source": "wouri", "annonce": "A0001", "chemin": tmp_path / nom}


# ------------------------------------------------------------------ téléchargeur
def test_image_telechargee_verifiee_et_decrite(tmp_path):
    async def scenario(client, connexion):
        return await Telechargeur(client, connexion, "2026-11-30").telecharger(image(tmp_path, "p1-1200.jpg"))

    resultat, _, connexion = lancer(scenario)
    assert resultat["statut"] == "telechargee"
    assert (tmp_path / "p1-1200.jpg").read_bytes() == JPEG
    assert not list(tmp_path.glob("*.part"))
    sha, marque, lat, lon, etag = connexion.execute(
        "SELECT sha256, marque, latitude, longitude, etag FROM images").fetchone()
    assert sha == hashlib.sha256(JPEG).hexdigest()
    assert (marque, lat, lon, etag) == ("Tecno", 4.05, 9.71, ETAG)
    assert resultat["description"] == "controle=0123456789abcdef"     # jeton caché dans l'EXIF


def test_seconde_execution_304_sans_retelechargement(tmp_path):
    async def scenario(client, connexion):
        telechargeur = Telechargeur(client, connexion, "2026-11-30")
        premier = await telechargeur.telecharger(image(tmp_path, "p1-1200.jpg"))
        (tmp_path / "p1-1200.jpg").touch()
        second = await telechargeur.telecharger(image(tmp_path, "p1-1200.jpg"))
        return premier, second

    (premier, second), site, connexion = lancer(scenario)
    assert (premier["statut"], second["statut"]) == ("telechargee", "inchangee")
    assert site.demandes[-1] == ("/images/a/p1-1200.jpg", ETAG)         # If-None-Match envoyé
    assert connexion.execute("SELECT statut, sha256 IS NOT NULL FROM images").fetchone() == ("inchangee", 1)
    assert connexion.execute("SELECT statut, octets FROM requetes WHERE url LIKE '%p1-1200%' ORDER BY rowid"
                             ).fetchall() == [(200, len(JPEG)), (304, 0)]


@pytest.mark.parametrize("nom, raison", [
    ("page.jpg", "type annoncé text/html"),
    ("deguisee.jpg", "pas une image"),
    ("enorme.jpg", "taille annoncée"),
])
def test_ce_qui_n_est_pas_une_image_est_refuse(tmp_path, nom, raison):
    async def scenario(client, connexion):
        return await Telechargeur(client, connexion, "2026-11-30").telecharger(image(tmp_path, nom))

    resultat, _, connexion = lancer(scenario)
    assert resultat["statut"] == "refusee" and raison in resultat["detail"]
    assert not (tmp_path / nom).exists() and not list(tmp_path.glob("*.part"))


def test_le_corps_d_un_fichier_trop_gros_n_est_pas_lu(tmp_path):
    async def scenario(client, connexion):
        return await Telechargeur(client, connexion, "2026-11-30").telecharger(image(tmp_path, "enorme.jpg"))

    ENORME.lu = False
    _, _, connexion = lancer(scenario)
    assert ENORME.lu is False                                   # refusé sur la taille annoncée, corps jamais lu
    assert connexion.execute("SELECT octets FROM requetes WHERE url LIKE '%enorme%'").fetchone() == (0,)


def test_reprise_apres_erreur_temporaire(tmp_path):
    async def scenario(client, connexion):
        return await Telechargeur(client, connexion, "2026-11-30").telecharger(image(tmp_path, "lent.jpg"))

    resultat, site, connexion = lancer(scenario)
    assert resultat["statut"] == "telechargee"
    assert [s for (s,) in connexion.execute("SELECT statut FROM requetes WHERE url LIKE '%lent%'")] == [503, 503, 200]


def test_adresse_interdite_jamais_demandee(tmp_path):
    cible = {"url": f"{SITE}/images/originaux/p1.jpg", "source": "wouri", "annonce": "A0001",
             "chemin": tmp_path / "p1.jpg"}

    async def scenario(client, connexion):
        return await Telechargeur(client, connexion, "2026-11-30").telecharger(cible)

    resultat, site, _ = lancer(scenario)
    assert resultat["statut"] == "erreur" and "AdresseInterdite" in resultat["detail"]
    assert "/images/originaux/p1.jpg" not in site.chemins()


def test_plusieurs_images_en_parallele(tmp_path):
    images = [image(tmp_path, "p1-1200.jpg"), image(tmp_path, "page.jpg"), image(tmp_path, "absente.jpg")]

    async def scenario(client, connexion):
        return await Telechargeur(client, connexion, "2026-11-30").tout_telecharger(images)

    resultats, _, _ = lancer(scenario)
    assert sorted(r["statut"] for r in resultats) == ["erreur", "refusee", "telechargee"]


# ------------------------------------------------------------------ empreintes et EXIF
def test_empreinte_perceptuelle(tmp_path):
    (tmp_path / "a.jpg").write_bytes(photo(largeur=800))
    (tmp_path / "a_reduite.jpg").write_bytes(photo(largeur=300))          # même photo, plus petite
    autre = Image.new("RGB", (800, 600), "white")
    ImageDraw.Draw(autre).rectangle([500, 300, 780, 580], fill="black")
    autre.save(tmp_path / "c.jpg")
    a, a2, c = dhash(tmp_path / "a.jpg"), dhash(tmp_path / "a_reduite.jpg"), dhash(tmp_path / "c.jpg")
    assert len(a) == 16
    assert distance(a, a2) <= 4                     # presque identiques
    assert distance(a, c) > 15                      # différentes


def test_exif_sans_gps(tmp_path):
    (tmp_path / "x.jpg").write_bytes(photo())
    exif = lire_exif(tmp_path / "x.jpg")
    assert (exif["marque"], exif["modele"], exif["date_prise"]) == ("Tecno", "Camon 30", "2026:10:03 14:22:10")
    assert exif["latitude"] is None and exif["longitude"] is None


# ------------------------------------------------------------------ Commons
def fichier_commons(titre, licence, auteur='<a href="//commons.wikimedia.org/wiki/User:X">Jean <b>Mbarga</b></a>',
                    largeur=800):
    return {"title": f"File:{titre}", "imageinfo": [{
        "descriptionurl": f"https://commons.wikimedia.org/wiki/File:{titre}",
        "thumburl": f"https://upload.wikimedia.org/thumb/{titre}/800px-{titre}", "thumbwidth": largeur,
        "thumbheight": 600, "sha1": "ab" * 20, "mime": "image/jpeg",
        "extmetadata": {"LicenseShortName": {"value": licence}, "Artist": {"value": auteur},
                        "AttributionRequired": {"value": "true"}}}]}


@pytest.mark.parametrize("licence, attendu", [
    ("CC BY-SA 4.0", True), ("CC BY 2.0", True), ("CC0", True), ("Public domain", True), ("CC-BY-SA-3.0", True),
    ("CC BY-SA 3.0 de", True), ("CC BY-NC 2.0", False), ("CC BY-NC-SA 4.0", False), ("CC BY-ND 4.0", False),
    ("GFDL", False), ("", False),
])
def test_licences_autorisees(licence, attendu):
    assert commons.licence_autorisee(licence) is attendu


def test_fiche_commons_et_mention_de_credit():
    fiche = commons.decrire(fichier_commons("Douala_port.jpg", "CC BY-SA 4.0"), "Douala")
    assert fiche["retenue"] and fiche["auteur"] == "Jean Mbarga"            # HTML retiré
    assert fiche["mention"] == ("Photo : Jean Mbarga, licence CC BY-SA 4.0, via Wikimedia Commons "
                                "(https://commons.wikimedia.org/wiki/File:Douala_port.jpg)")
    refusee = commons.decrire(fichier_commons("x.jpg", "CC BY-NC 2.0"), "Douala")
    assert not refusee["retenue"] and "licence non autorisée" in refusee["raison"] and refusee["mention"] is None


def test_api_commons_suit_la_continuation():
    paquets = {
        None: {"continue": {"gcmcontinue": "page2", "continue": "gcmcontinue||"},
               "query": {"pages": [fichier_commons("a.jpg", "CC0")]}},
        "page2": {"query": {"pages": [fichier_commons("b.jpg", "CC BY-NC 2.0")]}},
    }
    vues = []

    def api(requete):
        vues.append((requete.url.params.get("gcmtitle"), requete.url.params.get("gcmcontinue"),
                     requete.headers["User-Agent"]))
        return httpx2.Response(200, json=paquets[requete.url.params.get("gcmcontinue")])

    async def scenario(client, connexion):
        return await commons.fichiers_de_categorie(client, "Category:Douala")

    (fichiers, n), _, _ = lancer(scenario, site=api)
    assert [f["title"] for f in fichiers] == ["File:a.jpg", "File:b.jpg"] and n == 2
    assert [(t, c) for t, c, _ in vues] == [("Category:Douala", None), ("Category:Douala", "page2")]
    assert vues[0][2] == CONFIG.ua_commons                                  # User-Agent conforme à Wikimedia


def test_miniature_de_plus_de_800_px_non_retenue():
    trop_large = fichier_commons("Port.jpg", "CC BY-SA 4.0")
    trop_large["imageinfo"][0]["thumburl"] = "https://thumb.wikimedia.org/x/960px-Port.jpg?utm_source=x"
    fiche = commons.decrire(trop_large, "Douala")
    assert not fiche["retenue"] and "800 px" in fiche["raison"]


def test_miniature_servie_par_thumb_wikimedia_acceptee():
    from commun.client import COMMONS, ClientVigie as Client
    assert Client(CONFIG).source("https://thumb.wikimedia.org/wikipedia/commons/thumb/a/ab/X.jpg/500px-X.jpg") == COMMONS


def test_image_plus_large_que_permis_refusee(tmp_path):
    cible = {**image(tmp_path, "p1-1200.jpg"), "largeur_max": 300}        # la photo de test fait 400 px

    async def scenario(client, connexion):
        return await Telechargeur(client, connexion, "2026-11-30").telecharger(cible)

    resultat, _, _ = lancer(scenario)
    assert resultat["statut"] == "refusee" and "400 px de large" in resultat["detail"]
    assert not (tmp_path / "p1-1200.jpg").exists()
