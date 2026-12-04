"""Volet Cybersécurité : extraction des positions GPS et suppression des métadonnées EXIF."""
from pathlib import Path
from PIL import Image

from commun.base import BASE, ouvrir_base


def lister_photos_gps(chemin_base=BASE):
    """Retourne les photos contenant une position GPS (annonce, partenaire, lat, lon, appareil)."""
    with ouvrir_base(chemin_base) as connexion:
        connexion.row_factory = lambda cursor, row: {
            col[0]: row[i] for i, col in enumerate(cursor.description)
        }
        curseur = connexion.execute(
            """
            SELECT DISTINCT
                COALESCE(i.annonce, 'Photo partenaire') AS annonce,
                COALESCE(a.partenaire_nom, p.nom, a.partenaire, pv.partenaire, 'Inconnu') AS partenaire,
                i.latitude,
                i.longitude,
                TRIM(COALESCE(i.marque, '') || ' ' || COALESCE(i.modele, '')) AS appareil,
                i.chemin
            FROM images i
            LEFT JOIN annonces a ON a.id = i.annonce
            LEFT JOIN photos_ville pv ON pv.url = i.url
            LEFT JOIN partenaires p ON p.id = pv.partenaire
            WHERE i.latitude IS NOT NULL AND i.longitude IS NOT NULL
            ORDER BY annonce
            """
        )
        resultats = curseur.fetchall()
    for r in resultats:
        if not r["appareil"]:
            r["appareil"] = "Non renseigné"
    return resultats


def nettoyer_exif(chemin_source, chemin_destination=None):
    """Retire toutes les métadonnées (EXIF, GPS, commentaires) d'une image avant republication."""
    src = Path(chemin_source)
    dst = Path(chemin_destination) if chemin_destination else src
    dst.parent.mkdir(parents=True, exist_ok=True)

    with Image.open(src) as img:
        format_img = img.format or "JPEG"
        propre = Image.new(img.mode, img.size)
        donnees = img.get_flattened_data() if hasattr(img, "get_flattened_data") else list(img.getdata())
        propre.putdata(donnees)
        propre.save(dst, format=format_img)

    return dst
