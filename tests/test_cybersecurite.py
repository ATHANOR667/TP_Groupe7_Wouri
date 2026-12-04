"""Tests automatisés du Volet Cybersécurité (EXIF GPS, suppression EXIF, détection de robot)."""
import sqlite3
from PIL import Image, ExifTags
from PIL.TiffImagePlugin import IFDRational

from cybersecurite.analyse_log import analyser_journal, detecter_robots_malveillants
from cybersecurite.exif_gps import lister_photos_gps, nettoyer_exif
from mission2.pipelines import SCHEMA as SCHEMA_M2
from mission4.empreintes import lire_exif
from mission4.telechargeur import SCHEMA as SCHEMA_M4


def _creer_image_avec_exif(chemin):
    """Génère une image JPEG contenant des métadonnées EXIF et GPS."""
    img = Image.new("RGB", (64, 64), color=(120, 180, 200))
    exif = Image.Exif()
    exif[ExifTags.Base.Make] = "Canon"
    exif[ExifTags.Base.Model] = "EOS 80D"
    exif[ExifTags.Base.DateTime] = "2026:10:15 14:30:00"
    exif[ExifTags.IFD.GPSInfo] = {
        1: "N",
        2: (IFDRational(4, 1), IFDRational(3, 1), IFDRational(0, 1)),
        3: "E",
        4: (IFDRational(9, 1), IFDRational(42, 1), IFDRational(0, 1)),
    }
    img.save(chemin, format="JPEG", exif=exif.tobytes())


def test_nettoyer_exif_supprime_toutes_les_metadonnees(tmp_path):
    originale = tmp_path / "avec_exif.jpg"
    nettoyee = tmp_path / "sans_exif.jpg"
    _creer_image_avec_exif(originale)

    avant = lire_exif(originale)
    assert avant["marque"] == "Canon"
    assert avant["latitude"] is not None

    nettoyer_exif(originale, nettoyee)

    apres = lire_exif(nettoyee)
    assert apres["marque"] is None
    assert apres["modele"] is None
    assert apres["date_prise"] is None
    assert apres["latitude"] is None
    assert apres["longitude"] is None
    with Image.open(nettoyee) as verif:
        assert len(verif.getexif()) == 0


def test_lister_photos_gps(tmp_path):
    db = tmp_path / "test.sqlite"
    with sqlite3.connect(db) as conn:
        conn.executescript(SCHEMA_M2)
        conn.executescript(SCHEMA_M4)
        conn.execute(
            "INSERT INTO annonces (id, jour, titre, partenaire, partenaire_nom) VALUES (?, ?, ?, ?, ?)",
            ("a0001", "2026-12-04", "Livre Test", "p1", "Librairie du Port"),
        )
        conn.execute(
            """INSERT INTO images (url, source, annonce, marque, modele, latitude, longitude, statut, dernier_jour, verifiee_le)
               VALUES (?, 'wouri', ?, 'Samsung', 'Galaxy S23', 4.0511, 9.7679, 'telechargee', '2026-12-04', '2026-12-04')""",
            ("http://wouri.test", "a0001"),
        )

    gps = lister_photos_gps(db)
    assert len(gps) == 1
    assert gps[0]["annonce"] == "a0001"
    assert gps[0]["partenaire"] == "Librairie du Port"
    assert gps[0]["latitude"] == 4.0511
    assert gps[0]["appareil"] == "Samsung Galaxy S23"


def test_detection_robot_sans_faux_positif_humain():
    robots_txt = "User-agent: *\nDisallow: /recherche\nDisallow: /images/originaux/\nCrawl-delay: 1\n"
    lignes = [
        '192.168.1.10 - - [14/Nov/2026:10:00:01 +0100] "GET / HTTP/1.1" 200 4500 "-" "Mozilla/5.0 (X11; Linux x86_64)"',
        '192.168.1.10 - - [14/Nov/2026:10:00:15 +0100] "GET /annonces/ HTTP/1.1" 200 5200 "-" "Mozilla/5.0 (X11; Linux x86_64)"',
        '192.168.1.10 - - [14/Nov/2026:10:00:40 +0100] "GET /images/a1-400.jpg HTTP/1.1" 200 12000 "-" "Mozilla/5.0 (X11; Linux x86_64)"',
    ]
    for i in range(140):
        chemin = f"/images/originaux/img_{i}.jpg" if i < 5 else f"/images/a{i}-1200.jpg"
        minute = 12
        seconde = i % 60
        lignes.append(
            f'154.72.154.73 - - [14/Nov/2026:14:{minute:02d}:{seconde:02d} +0100] "GET {chemin} HTTP/1.1" 200 85000 "-" "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"'
        )

    stats = analyser_journal("\n".join(lignes), texte_robots=robots_txt)
    suspects = detecter_robots_malveillants(stats)

    assert len(suspects) == 1
    assert suspects[0]["ip"] == "154.72.154.73"
    assert suspects[0]["nb_interdites_robots"] == 5
