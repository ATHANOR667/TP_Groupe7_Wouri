"""Mission 3 sans le site : un petit faux site reproduit les comportements à gérer.

- une galerie qui charge ses photos par JavaScript quand elle devient visible ;
- une image interdite par robots.txt, que le navigateur ne doit jamais obtenir ;
- un espace partenaire : formulaire + CSRF, cookie de session, API qui exige un en-tête.
"""
import asyncio
import hashlib
import io
import sqlite3
from pathlib import Path

import httpx2
import pytest
from PIL import Image

from commun.client import ClientVigie
from commun.journal import JournalRequetes
from mission2.pipelines import SCHEMA as SCHEMA_MISSION2
from mission3 import captures, espace
from mission3.navigateur import navigateur
from commun.config import Config
from tests.test_client import TempsSimule

# Adresse fictive : une requête qui échapperait au client ne pourrait atteindre aucun vrai site.
SITE = "http://wouri.test"
CONFIG = Config(wouri_url=SITE, groupe="G07", mot_de_passe="x", courriel="vigie@exemple.com")

ROBOTS = (Path(__file__).parent / "donnees" / "robots.txt").read_text(encoding="utf-8")


def png(couleur):
    tampon = io.BytesIO()
    Image.new("RGB", (40, 30), couleur).save(tampon, "PNG")
    return tampon.getvalue()


FICHE = """<!DOCTYPE html><html><head><meta charset="utf-8"></head><body>
<article class="annonce" data-id="A0001">
  <h1>Le dernier train</h1><p class="prix">Prix : 11 500 FCFA</p>
  <img class="photo-principale" src="/images/a/p1-800.png"
       srcset="/images/a/p1-400.png 400w, /images/a/p1-800.png 800w" width="280" height="210">
  <img class="interdite" src="/images/originaux/p1.png" width="10" height="10">
  <div style="height: 2500px"></div>
  <div class="galerie-suite" data-annonce="A0001" data-nb="2"><p>Autres photos…</p></div>
</article>
<script>
const suite = document.querySelector('.galerie-suite');
new IntersectionObserver(async (e, obs) => {
  if (!e.some((x) => x.isIntersecting)) return;
  obs.disconnect();
  const d = await (await fetch('/api/annonces/A0001/photos')).json();
  suite.innerHTML = '';
  for (const p of d.photos) { const i = document.createElement('img'); i.src = p.src; i.srcset = p.srcset; suite.appendChild(i); }
}).observe(suite);
</script></body></html>"""

CONNEXION = """<!DOCTYPE html><html><body><h1>Espace partenaire</h1>{erreur}
<form method="post" action="/espace/connexion" id="form-connexion">
  <input type="hidden" name="csrf" value="jeton-csrf-42">
  <input name="identifiant" id="identifiant"><input name="mot_de_passe" id="mot_de_passe" type="password">
  <button type="submit">Se connecter</button></form></body></html>"""

TABLEAU = """<!DOCTYPE html><html><body><div id="tableau"></div><script>
fetch('/espace/api/statistiques', {headers: {'X-Requested-With': 'fetch'}}).then((r) => r.json())
  .then((d) => { document.getElementById('tableau').textContent = d.annonces.length + ' annonces'; });
</script></body></html>"""


class FauxSite:
    def __init__(self):
        self.demandes = []          # (méthode, chemin, User-Agent)

    def __call__(self, requete):
        chemin = requete.url.path
        self.demandes.append((requete.method, chemin, requete.headers.get("User-Agent")))
        connecte = "session=ok" in requete.headers.get("Cookie", "")
        if chemin == "/robots.txt":
            return httpx2.Response(200, text=ROBOTS)
        if chemin == "/annonce/a0001":
            return httpx2.Response(200, html=FICHE)
        if chemin == "/api/annonces/A0001/photos":
            photos = [{"src": f"/images/a/p{k}-400.png", "srcset": f"/images/a/p{k}-400.png 400w"} for k in (2, 3)]
            return httpx2.Response(200, json={"photos": photos, "controle": "abcdef0123456789"})
        if chemin.startswith("/images/a/"):
            return httpx2.Response(200, content=png("orange"), headers={"Content-Type": "image/png"})
        if chemin == "/espace/connexion" and requete.method == "GET":
            erreur = '<p class="erreur">Identifiants incorrects.</p>' if "erreur" in str(requete.url) else ""
            return httpx2.Response(200, html=CONNEXION.format(erreur=erreur))
        if chemin == "/espace/connexion":
            formulaire = dict(x.split("=", 1) for x in requete.content.decode().split("&"))
            if formulaire.get("csrf") != "jeton-csrf-42":
                return httpx2.Response(403)
            if formulaire.get("identifiant") == "G07" and formulaire.get("mot_de_passe") == "vigie2026":
                return httpx2.Response(302, headers={"Location": "/espace/", "Set-Cookie": "session=ok; Path=/"})
            return httpx2.Response(302, headers={"Location": "/espace/connexion?erreur=1"})
        if chemin == "/espace/" and connecte:
            return httpx2.Response(200, html=TABLEAU)
        if chemin == "/espace/api/statistiques" and connecte:
            if requete.headers.get("X-Requested-With") != "fetch":
                return httpx2.Response(400, json={"erreur": "en-tête manquant"})
            return httpx2.Response(200, json={"genere_le": "2026-11-30T10:00:00", "controle": "0011223344556677",
                                              "annonces": [{"annonce": "A0001", "vues": 12, "clics": 3,
                                                            "ajouts_panier": 1, "ventes": 0}]})
        if chemin.startswith("/espace/"):
            return httpx2.Response(302, headers={"Location": "/espace/connexion"})
        return httpx2.Response(404)

    def chemins(self):
        return [chemin for _, chemin, _ in self.demandes]


def executer(scenario, config=CONFIG):
    site, temps = FauxSite(), TempsSimule()
    connexion = sqlite3.connect(":memory:")
    connexion.executescript(SCHEMA_MISSION2)
    connexion.execute(captures.SCHEMA)
    connexion.execute(espace.SCHEMA)

    async def principal():
        async with ClientVigie(config, journal=JournalRequetes(connexion), transport=httpx2.MockTransport(site),
                               horloge=temps.horloge, dormir=temps.dormir) as client:
            async with navigateur(client) as nav:
                return await scenario(client, nav, connexion)

    return asyncio.run(principal()), site, connexion


# ------------------------------------------------------------------ captures
@pytest.fixture(scope="module")
def capture(tmp_path_factory):
    dossier = tmp_path_factory.mktemp("captures")

    async def scenario(client, nav, connexion):
        page = await nav.contexte.new_page()
        resultat = await captures.capturer_fiche(page, "A0001", SITE + "/annonce/a0001", "2026-11-30", dossier)
        captures.enregistrer(connexion, resultat, nav.description)
        captures.enregistrer_jetons(connexion, nav.relais.jetons, "2026-11-30")
        return resultat, nav.relais.refusees

    (resultat, refusees), site, connexion = executer(scenario)
    return {"resultat": resultat, "refusees": refusees, "site": site, "connexion": connexion, "dossier": dossier}


def test_la_galerie_est_chargee_avant_la_capture(capture):
    assert capture["resultat"]["complete"] is True
    assert "/api/annonces/A0001/photos" in capture["site"].chemins()


def test_capture_enregistree_avec_son_empreinte(capture):
    fichier = capture["dossier"] / "2026-11-30" / "A0001.png"
    assert fichier.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
    sha, navigateur_ = capture["connexion"].execute(
        "SELECT sha256, navigateur FROM captures WHERE annonce = 'A0001'").fetchone()
    assert sha == hashlib.sha256(fichier.read_bytes()).hexdigest()
    assert navigateur_.startswith("chromium ") and "1280x900 x2" in navigateur_


def test_photos_decouvertes_au_rendu_ajoutees(capture):
    lignes = capture["connexion"].execute("SELECT url, largeur FROM photos WHERE source = 'rendu' ORDER BY url").fetchall()
    assert lignes == [(SITE + "/images/a/p1-400.png", 400), (SITE + "/images/a/p1-800.png", 800),
                      (SITE + "/images/a/p2-400.png", 400), (SITE + "/images/a/p3-400.png", 400)]


def test_jeton_de_l_api_enregistre(capture):
    assert capture["connexion"].execute("SELECT chemin, jeton, source FROM controles").fetchall() == [
        ("/api/annonces/A0001/photos", "abcdef0123456789", "api")]


def test_image_interdite_jamais_demandee(capture):
    assert "/images/originaux/p1.png" not in capture["site"].chemins()
    assert capture["refusees"] == [SITE + "/images/originaux/p1.png"]


def test_toutes_les_requetes_du_navigateur_passent_par_le_client(capture):
    assert {ua for _, _, ua in capture["site"].demandes} == {CONFIG.ua_wouri}
    en_base = capture["connexion"].execute("SELECT COUNT(*) FROM requetes").fetchone()[0]
    assert en_base == len(capture["site"].demandes)


# ------------------------------------------------------------------ espace partenaire
def test_connexion_puis_rejeu_direct_de_l_api():
    async def scenario(client, nav, connexion):
        requete = await espace.se_connecter(nav.contexte, SITE, "G07", "vigie2026")
        donnees = await espace.rejouer_api(client, requete)
        return requete, espace.enregistrer_statistiques(connexion, donnees, "2026-11-30")

    (requete, (enregistrees, rejetees)), site, connexion = executer(scenario)
    assert requete["url"] == SITE + "/espace/api/statistiques"
    assert requete["entetes"].get("x-requested-with") == "fetch"      # repéré sur la requête du tableau de bord
    assert (enregistrees, rejetees) == (1, [])
    assert connexion.execute("SELECT annonce, vues, ventes FROM statistiques").fetchall() == [("A0001", 12, 0)]
    # L'API a été appelée deux fois : par le tableau de bord (navigateur), puis par notre rejeu direct.
    assert site.chemins().count("/espace/api/statistiques") == 2
    # La redirection après connexion (302 -> /espace/) est passée par le client, cookie compris.
    assert ("GET", "/espace/") in [(m, c) for m, c, _ in site.demandes]
    assert {ua for _, _, ua in site.demandes} == {CONFIG.ua_wouri}


def test_mauvais_mot_de_passe():
    async def scenario(client, nav, connexion):
        with pytest.raises(espace.ConnexionRefusee):
            await espace.se_connecter(nav.contexte, SITE, "G07", "mauvais")

    executer(scenario)
