"""Mission 6 sans le site : enchaînement des étapes, rapport, absence de doublons."""
import sqlite3
import sys

from commun.journal import SCHEMA as SCHEMA_REQUETES
from mission2.pipelines import SCHEMA as SCHEMA_MISSION2
from mission3.captures import SCHEMA as SCHEMA_CAPTURES
from mission3.espace import SCHEMA as SCHEMA_STATISTIQUES
from mission4.commons import SCHEMA as SCHEMA_COMMONS
from mission4.telechargeur import SCHEMA as SCHEMA_IMAGES
from mission5 import doublons, reference, verification
from mission5.ocr import Lecture
from mission6 import orchestre, rapport
from mission6.orchestre import StatutEtape

TOUS_LES_SCHEMAS = [SCHEMA_MISSION2, SCHEMA_CAPTURES, SCHEMA_STATISTIQUES, SCHEMA_COMMONS, SCHEMA_IMAGES,
                    verification.SCHEMA, doublons.SCHEMA, reference.SCHEMA, orchestre.SCHEMA, SCHEMA_REQUETES]


def base():
    connexion = sqlite3.connect(":memory:")
    for schema in TOUS_LES_SCHEMAS:
        connexion.executescript(schema)
    return connexion


def python(code):
    return [sys.executable, "-c", code]


# ------------------------------------------------------------------ enchaînement
def test_une_etape_en_echec_n_interrompt_pas_les_suivantes(tmp_path):
    connexion = base()
    etapes = [
        ("collecte", "réussit", python("print('158 annonces')"), 30),
        ("captures", "plante", python("raise SystemExit('navigateur introuvable')"), 30),
        ("images", "trop longue", python("import time; time.sleep(30)"), 0.5),
        ("lecture", "réussit après les échecs", python("print('lecture faite')"), 30),
    ]
    vues = []
    statuts = orchestre.executer(connexion, "2026-11-30_06-00-00", etapes, tmp_path,
                                 avant=lambda nom, _: vues.append(nom))
    assert vues == ["collecte", "captures", "images", "lecture"]
    assert statuts == {"collecte": StatutEtape.REUSSIE, "captures": StatutEtape.ECHOUEE,
                       "images": StatutEtape.EXPIREE, "lecture": StatutEtape.REUSSIE}
    assert connexion.execute("SELECT etape, code FROM executions WHERE statut != 'reussie' ORDER BY debut"
                             ).fetchall() == [("captures", 1), ("images", None)]
    assert "navigateur introuvable" in (tmp_path / "captures.log").read_text()      # la cause est journalisée
    assert "délai" in (tmp_path / "images.log").read_text()
    assert "lecture faite" in (tmp_path / "lecture.log").read_text()


def test_script_absent_journalise_sans_arreter(tmp_path):
    connexion = base()
    statuts = orchestre.executer(connexion, "x", [("collecte", "", ["/chemin/inexistant/python"], 5)], tmp_path)
    assert statuts == {"collecte": StatutEtape.ECHOUEE}
    assert "lancement impossible" in (tmp_path / "collecte.log").read_text()


def test_les_etapes_de_la_vigie_dans_l_ordre():
    assert [nom for nom, *_ in orchestre.ETAPES] == ["collecte", "captures", "images", "lecture"]
    assert all(orchestre.commande(script)[1].endswith(script[0]) for _, _, script, _ in orchestre.ETAPES)


def test_statut_etape_porte_son_libelle_et_sa_couleur():
    assert [(s.label(), s.color()) for s in StatutEtape] == [
        ("Réussie", "succes"), ("En échec", "danger"), ("Délai dépassé", "attention")]


# ------------------------------------------------------------------ pas de doublons
def test_toutes_les_tables_ont_une_cle_sauf_le_journal_des_requetes():
    """Une clé primaire par table : une seconde exécution le même jour remplace les lignes au lieu de les doubler.
    Seule la table requetes est un journal : chaque requête envoyée y est une nouvelle ligne, par principe."""
    connexion = base()
    tables = [t for (t,) in connexion.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
    sans_cle = [t for t in tables if not any(col[5] for col in connexion.execute(f"PRAGMA table_info({t})"))]
    assert sans_cle == ["requetes"]


def test_verifications_deux_fois_le_meme_jour():
    connexion = base()
    for _ in range(2):
        verification.enregistrer(connexion, "2026-11-30", "A0017", 13000, Lecture(prix_lu=10500, bandeau=True),
                                 "donnees/captures/2026-11-30/A0017.png", "recadrage")
    assert connexion.execute("SELECT COUNT(*) FROM verifications").fetchone() == (1,)


# ------------------------------------------------------------------ rapport
def remplir(connexion):
    j = "2026-11-30"
    connexion.execute("INSERT INTO annonces (id, jour, titre, prix, partenaire_nom, ville) VALUES "
                      "('A0017', ?, 'La mémoire <script>du</script> Wouri', 13000, 'Bouquinerie Ndé', 'Bafoussam'), "
                      "('A0001', ?, 'Le dernier train', 11500, 'Plumes du Centre', 'Douala')", (j, j))
    connexion.execute("INSERT INTO captures VALUES ('A0017', ?, 'donnees/captures/2026-11-30/A0017.png', 'x', ?, 'u', 'c', 1)",
                      (j, j))
    verification.enregistrer(connexion, j, "A0017", 13000, Lecture(prix_lu=10500, bandeau=True),
                             "donnees/captures/2026-11-30/A0017.png", "recadrage")
    verification.enregistrer(connexion, j, "A0001", 11500, Lecture(prix_lu=11500), "donnees/captures/x.png", "recadrage")
    connexion.execute("INSERT INTO images (url, source, annonce, chemin, latitude, longitude, marque, modele, statut, "
                      "dernier_jour, verifiee_le) VALUES ('http://wouri.test/images/a/p1-1200.jpg', 'wouri', 'A0001', "
                      "'/tmp/p1.jpg', 4.05, 9.71, 'Tecno', 'Camon 30', 'telechargee', ?, '2026-11-30T06:10:00')", (j,))
    connexion.execute("INSERT INTO images (url, source, statut, detail, dernier_jour, verifiee_le) VALUES "
                      "('http://wouri.test/images/a/x.jpg', 'wouri', 'refusee', 'type annoncé text/html', ?, "
                      "'2026-11-30T06:11:00')", (j,))
    connexion.execute("INSERT INTO images (url, source, chemin, statut, dernier_jour, verifiee_le) VALUES "
                      "('https://upload.wikimedia.org/a/500px-Port.jpg', 'commons', '/tmp/Port.jpg', 'telechargee', ?, "
                      "'2026-11-30T06:12:00')", (j,))
    connexion.execute("INSERT INTO commons (titre, jour, ville, page, miniature, retenue, mention) VALUES "
                      "('File:Port.jpg', ?, 'Douala', 'https://commons.wikimedia.org/wiki/File:Port.jpg', "
                      "'https://upload.wikimedia.org/a/500px-Port.jpg', 1, 'Photo : Jean Mbarga, licence CC BY-SA 4.0, "
                      "via Wikimedia Commons')", (j,))
    connexion.execute("INSERT INTO requetes VALUES ('wouri', 'http://wouri.test/annonces/?page=3', NULL, 0, 30000, "
                      "'2026-11-30T06:05:00')")
    connexion.execute("INSERT INTO requetes VALUES ('wouri', 'http://wouri.test/ancienne', NULL, 0, 1, "
                      "'2026-11-29T06:05:00')")            # erreur d'une exécution précédente : absente du rapport


def test_rapport_complet(tmp_path):
    connexion = base()
    remplir(connexion)
    journaux = tmp_path / "journaux"
    orchestre.executer(connexion, "2026-11-30_06-00-00",
                       [("captures", "Captures", python("print('Chromium introuvable')\nraise SystemExit(1)"), 30)],
                       journaux)
    chemin = rapport.generer(connexion, "2026-11-30_06-00-00", "2026-11-30T06:00:00", tmp_path / "rapports")
    page = chemin.read_text(encoding="utf-8")

    assert chemin.name == "rapport-2026-11-30_06-00-00.html"
    assert "Annonces signalées (1)" in page and "A0017" in page and "10 500 FCFA" in page   # A0001 conforme : absente
    assert "A0017.png" in page and "<img class=\"capture\"" in page                              # avec sa capture
    assert "&lt;script&gt;" in page and "<script>" not in page                                   # titre échappé
    assert "4.05000" in page and "Tecno Camon 30" in page                                        # photo avec GPS
    assert "Photo : Jean Mbarga, licence CC BY-SA 4.0" in page                                    # crédit Commons
    assert "Chromium introuvable" in page and "En échec" in page                                  # étape en échec
    assert "/annonces/?page=3" in page and "/ancienne" not in page                                # erreurs de l'exécution
    assert "type annoncé text/html" in page


def test_rapport_sur_base_vide(tmp_path):
    """Première exécution où tout a échoué : le rapport est quand même produit."""
    connexion = sqlite3.connect(":memory:")
    connexion.execute(orchestre.SCHEMA)
    page = rapport.generer(connexion, "x", "2026-11-30T06:00:00", tmp_path).read_text(encoding="utf-8")
    assert "Aucune annonce signalée" in page and "Aucune photo avec position GPS" in page
