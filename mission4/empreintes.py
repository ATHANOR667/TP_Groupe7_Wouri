"""Empreinte perceptuelle et métadonnées EXIF d'une image (Pillow seulement).

dHash (« difference hash ») : on réduit l'image à 9 x 8 pixels en gris, puis, sur chaque ligne,
on note 1 si un pixel est plus clair que son voisin de droite, 0 sinon : 8 x 8 = 64 bits.
Deux images qui se ressemblent (même photo réduite, recompressée, un peu retouchée) ont des
empreintes qui diffèrent de très peu de bits : on compte ces bits (distance de Hamming).
"""
from PIL import ExifTags, Image

TAILLE = 8                      # empreinte de 8 x 8 = 64 bits, écrite en 16 caractères hexadécimaux


def dhash(chemin):
    with Image.open(chemin) as image:
        petite = image.convert("L").resize((TAILLE + 1, TAILLE), Image.Resampling.LANCZOS)
        pixels = list(petite.tobytes())          # un octet (niveau de gris) par pixel
    bits = 0
    for ligne in range(TAILLE):
        for colonne in range(TAILLE):
            gauche = pixels[ligne * (TAILLE + 1) + colonne]
            droite = pixels[ligne * (TAILLE + 1) + colonne + 1]
            bits = (bits << 1) | (gauche > droite)
    return f"{bits:016x}"


def distance(empreinte_a, empreinte_b):
    """Nombre de bits différents entre deux empreintes (0 = identiques, 64 = opposées)."""
    return bin(int(empreinte_a, 16) ^ int(empreinte_b, 16)).count("1")


def _degres(valeurs, reference):
    """(degrés, minutes, secondes) + N/S/E/W -> degrés décimaux (négatif au sud et à l'ouest)."""
    degres, minutes, secondes = (float(v) for v in valeurs)
    decimal = degres + minutes / 60 + secondes / 3600
    return round(-decimal if reference in ("S", "W") else decimal, 6)


def lire_exif(chemin):
    """Appareil, date de prise de vue, position GPS et description (champs absents = None)."""
    with Image.open(chemin) as image:
        largeur, hauteur = image.size
        exif = image.getexif()
    base, details = exif, exif.get_ifd(ExifTags.IFD.Exif)
    gps = exif.get_ifd(ExifTags.IFD.GPSInfo)
    latitude = longitude = None
    if ExifTags.GPS.GPSLatitude in gps and ExifTags.GPS.GPSLongitude in gps:
        latitude = _degres(gps[ExifTags.GPS.GPSLatitude], gps.get(ExifTags.GPS.GPSLatitudeRef, "N"))
        longitude = _degres(gps[ExifTags.GPS.GPSLongitude], gps.get(ExifTags.GPS.GPSLongitudeRef, "E"))
    return {
        "largeur_px": largeur, "hauteur_px": hauteur,
        "marque": base.get(ExifTags.Base.Make), "modele": base.get(ExifTags.Base.Model),
        "date_prise": details.get(ExifTags.Base.DateTimeOriginal) or base.get(ExifTags.Base.DateTime),
        "latitude": latitude, "longitude": longitude,
        "description": base.get(ExifTags.Base.ImageDescription),
        "nb_champs": len(base) + len(details) + len(gps),
    }
