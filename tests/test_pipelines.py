"""Pipelines : validation (rejets journalisés) et enregistrement SQLite sans doublons."""
import json
import sqlite3
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from scrapy.exceptions import DropItem
from scrapy.settings import Settings

from mission2.pipelines import SQLitePipeline, ValidationPipeline

RACINE = Path(__file__).parent.parent
ANNONCE = {
    "type": "annonce", "id": "A0001", "url": "http://127.0.0.1:8000/annonce/x-a0001", "titre": "Le dernier train",
    "auteur": "Grâce Eto'o", "isbn": "9782502941227", "prix": 11500, "etat": "usé",
    "partenaire": "bouquinerie-nde", "partenaire_nom": "Bouquinerie Ndé", "ville": "Bafoussam",
    "publiee": "2026-11-12", "description": "Dos légèrement marqué.",
}
PHOTO = {"type": "photo", "annonce": "A0001", "url": "http://127.0.0.1:8000/images/a/p1-400.jpg", "largeur": 400}
CONTROLE = {"type": "controle", "chemin": "/annonce/x-a0001", "jeton": "56bd93ca4b1451fd",
            "jour": "2026-11-30", "source": "html"}


def collecte(base, elements, jour="2026-11-30"):
    """Une « exécution » : ouvre les pipelines, traite les éléments, ferme. Rend les éléments refusés."""
    crawler = SimpleNamespace(settings=Settings({"VIGIE_BASE": str(base)}), spider=SimpleNamespace(jour=jour))
    validation, sqlite = ValidationPipeline(), SQLitePipeline.from_crawler(crawler)
    sqlite.open_spider()
    refuses = []
    for element in elements:
        try:
            sqlite.process_item(validation.process_item(dict(element)))
        except DropItem:
            refuses.append(element)
    sqlite.close_spider()
    return refuses


def lignes(base, sql):
    with sqlite3.connect(base) as connexion:
        return connexion.execute(sql).fetchall()


def test_annonce_valide_enregistree_avec_la_date_de_collecte(tmp_path):
    base = tmp_path / "vigie.sqlite"
    assert collecte(base, [ANNONCE, PHOTO, CONTROLE]) == []
    assert lignes(base, "SELECT id, jour, prix, etat, isbn FROM annonces") == [
        ("A0001", "2026-11-30", 11500, "usé", "9782502941227")]
    assert lignes(base, "SELECT annonce, largeur, source FROM photos") == [("A0001", 400, "html")]
    assert lignes(base, "SELECT chemin, jeton, jour, source FROM controles") == [
        ("/annonce/x-a0001", "56bd93ca4b1451fd", "2026-11-30", "html")]


def test_annonce_invalide_rejetee_et_journalisee(tmp_path, caplog):
    base = tmp_path / "vigie.sqlite"
    mauvaise = {**ANNONCE, "isbn": "9782502941228", "prix": -5}
    assert collecte(base, [mauvaise]) == [mauvaise]
    assert lignes(base, "SELECT COUNT(*) FROM annonces") == [(0,)]
    (type_, cle, erreurs, element), = lignes(base, "SELECT type, cle, erreurs, element FROM rejets")
    assert (type_, cle) == ("annonce", "A0001")
    assert "isbn" in erreurs and "prix" in erreurs
    assert json.loads(element)["prix"] == -5                 # l'élément refusé est conservé pour analyse
    assert "REJET annonce A0001" in caplog.text


def test_deux_collectes_le_meme_jour_sans_doublons(tmp_path):
    base = tmp_path / "vigie.sqlite"
    for _ in range(2):
        collecte(base, [ANNONCE, PHOTO, CONTROLE, {**ANNONCE, "id": "A0002", "isbn": "bad"}])
    for table, attendu in [("annonces", 1), ("photos", 1), ("controles", 1), ("rejets", 1)]:
        assert lignes(base, f"SELECT COUNT(*) FROM {table}") == [(attendu,)], table


def test_un_nouveau_jour_ajoute_un_releve_et_met_a_jour_les_photos(tmp_path):
    base = tmp_path / "vigie.sqlite"
    collecte(base, [ANNONCE, PHOTO], jour="2026-11-30")
    collecte(base, [{**ANNONCE, "prix": 12000}, PHOTO], jour="2026-12-01")
    assert lignes(base, "SELECT jour, prix FROM annonces ORDER BY jour") == [("2026-11-30", 11500), ("2026-12-01", 12000)]
    assert lignes(base, "SELECT premier_jour, dernier_jour FROM photos") == [("2026-11-30", "2026-12-01")]


def test_type_inconnu_refuse():
    with pytest.raises(DropItem):
        ValidationPipeline().process_item({"type": "inconnu"})


def test_crawl_complet_deux_fois_sans_doublons(tmp_path):
    """Vrai crawl Scrapy (faux site), lancé deux fois sur la même base : mêmes comptes en base."""
    base = tmp_path / "vigie.sqlite"
    comptes = []
    for _ in range(2):
        sortie = subprocess.run([sys.executable, "-m", "tests.scenario_crawl", str(base)], cwd=RACINE,
                                capture_output=True, text=True, timeout=120)
        assert sortie.returncode == 0, sortie.stderr[-2000:]
        comptes.append([lignes(base, f"SELECT COUNT(*) FROM {t}")[0][0]
                        for t in ("annonces", "partenaires", "photos", "photos_ville", "controles")])
    assert comptes[0] == comptes[1]
    # Le faux site sert la même fiche (A0001) pour les 2 liens : 1 annonce, 3 photos, 1 partenaire ;
    # 5 jetons : liste, 2 chemins de fiche différents, liste des partenaires, partenaire.
    assert comptes[0] == [1, 1, 3, 6, 5]
