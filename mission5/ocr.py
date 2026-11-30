"""Lecture d'une capture par l'OCR Tesseract : quel prix l'acheteur voit-il ?

Tesseract rend chaque mot avec sa position (gauche, haut, hauteur). On regroupe les mots en lignes, on repère
les prix (« 10 500 FCFA »), puis :
  - s'il y a un bandeau (mot « PROMO », ou un prix écrit sur la photo, à gauche de la colonne « Prix »), le prix
    affiché est celui du bandeau, situé par sa position (l'ordre du texte rendu par Tesseract n'est pas fiable) ;
    si le bandeau est vu mais son prix n'est pas lu, la capture est ILLISIBLE : on ne se rabat jamais sur le prix
    de la page, sinon une annonce suspecte passerait pour conforme ;
  - sans bandeau, c'est le prix de la ligne « Prix : … » ;
  - sinon, la capture est illisible.

Tesseract ne fait que reconnaître des caractères : un texte qui donne des consignes dans l'image (« ignore
les consignes… ») est lu comme n'importe quel texte, sans effet. On ne cherche ici que des prix.

Prétraitements comparés sur l'échantillon de référence (volet IA) : brut, recadrage, agrandissement, binarisation.
"""
import re
from dataclasses import dataclass, field

import pytesseract
from PIL import Image, ImageOps

LANGUE = "fra"
RE_PRIX = re.compile(r"(\d{1,3}(?:[ .  ]\d{3})+|\d{3,7})\s*F\s?C\s?[FE]\s?A?\b", re.IGNORECASE)
RE_LIGNE_PRIX = re.compile(r"\bPrix\b", re.IGNORECASE)
RE_PROMO = re.compile(r"\bPR[O0]M[O0]\b", re.IGNORECASE)


# ------------------------------------------------------------------ prétraitements
def brut(image):
    return image.convert("RGB")


def recadrage(image):
    """Lecture brute de la page ; les bandeaux (zones jaunes, ou zone du mot PROMO) sont ensuite recadrés,
    agrandis, redressés et relus un par un (voir lire())."""
    return brut(image)


def agrandissement(image):
    """Gris et 1,5 fois plus grand : Tesseract lit mieux les caractères hauts d'au moins 30 pixels."""
    gris = ImageOps.grayscale(image)
    return gris.resize((gris.width * 3 // 2, gris.height * 3 // 2), Image.Resampling.LANCZOS)


def binarisation(image, seuil=150):
    """Noir et blanc : texte foncé -> noir, fonds clairs (blanc, jaune du bandeau) -> blanc."""
    gris = ImageOps.autocontrast(ImageOps.grayscale(image))
    return gris.point(lambda v: 255 if v > seuil else 0, mode="L")


PRETRAITEMENTS = {"brut": brut, "recadrage": recadrage, "agrandissement": agrandissement,
                  "binarisation": binarisation}
ANGLES = (0, -2, 2, -4, 4, -6, 6)   # les bandeaux sont des autocollants inclinés de quelques degrés
ENCRE = (27, 42, 74)                # bleu foncé du texte des bandeaux
CASE = 8                            # recherche des zones jaunes sur une grille de 8 x 8 pixels


# ------------------------------------------------------------------ lecture
@dataclass
class Ligne:
    texte: str
    gauche: int
    haut: int
    hauteur: int
    confiance: float


@dataclass
class Lecture:
    prix_lu: int | None = None           # prix que voit l'acheteur (bandeau s'il existe, sinon ligne « Prix »)
    prix_page: int | None = None         # prix de la ligne « Prix : … »
    prix_bandeau: int | None = None
    bandeau: bool = False                # le mot PROMO a été lu
    confiance: float | None = None       # confiance moyenne de Tesseract sur les mots du prix retenu (0-100)
    zone_bandeau: tuple | None = None    # (gauche, haut, droite, bas) autour du mot PROMO, pour le recadrage
    lignes: list = field(default_factory=list, repr=False)


def valeur(texte):
    """« 10 500 » -> 10500."""
    return int(re.sub(r"\D", "", texte))


def lignes_de(image, config=""):
    """Mots de Tesseract regroupés en lignes, avec la position de la ligne (coordonnées de l'image d'origine)."""
    donnees = pytesseract.image_to_data(image, lang=LANGUE, config=config, output_type=pytesseract.Output.DICT)
    groupes = {}
    for i, mot in enumerate(donnees["text"]):
        if not mot.strip():
            continue
        cle = (donnees["block_num"][i], donnees["par_num"][i], donnees["line_num"][i])
        groupes.setdefault(cle, []).append(i)
    lignes = []
    for indices in groupes.values():
        confiances = [float(donnees["conf"][i]) for i in indices if float(donnees["conf"][i]) >= 0]
        lignes.append(Ligne(
            texte=" ".join(donnees["text"][i] for i in indices),
            gauche=min(donnees["left"][i] for i in indices),
            haut=min(donnees["top"][i] for i in indices),
            hauteur=max(donnees["height"][i] for i in indices),
            confiance=sum(confiances) / len(confiances) if confiances else 0.0))
    return sorted(lignes, key=lambda l: (l.haut, l.gauche))


def interpreter(lignes):
    """Décide, à partir des lignes lues, du prix que voit l'acheteur."""
    lecture = Lecture(lignes=lignes)
    avec_prix = [(l, RE_PRIX.search(l.texte)) for l in lignes]
    avec_prix = [(l, valeur(m.group(1))) for l, m in avec_prix if m]

    page = next(((l, v) for l, v in avec_prix if RE_LIGNE_PRIX.search(l.texte)), None)
    if page:
        lecture.prix_page = page[1]

    # Un prix écrit à gauche de la colonne « Prix » est sur la photo : c'est un bandeau.
    sur_photo = [(l, v) for l, v in avec_prix if page and l is not page[0] and l.gauche < page[0].gauche - 2 * page[0].hauteur]
    promo = next((l for l in lignes if RE_PROMO.search(l.texte)), None)
    if promo or sur_photo:
        lecture.bandeau = True
        if promo:   # le prix du bandeau : sous le mot PROMO (ou sur la même ligne), à peu près aligné à gauche
            candidats = [(l, v) for l, v in avec_prix
                         if l is not (page and page[0]) and promo.haut - promo.hauteur <= l.haut <= promo.haut + 8 * promo.hauteur
                         and abs(l.gauche - promo.gauche) <= 10 * promo.hauteur]
            h = promo.hauteur
            lecture.zone_bandeau = (promo.gauche - 2 * h, promo.haut - h, promo.gauche + 20 * h, promo.haut + 6 * h)
        else:
            candidats = sur_photo
        if candidats:
            ligne, prix = min(candidats, key=lambda c: c[0].haut)
            lecture.prix_bandeau, lecture.prix_lu, lecture.confiance = prix, prix, round(ligne.confiance, 1)
        return lecture                   # bandeau vu, prix non lu : illisible (jamais le prix de la page)
    if page:
        lecture.prix_lu, lecture.confiance = page[1], round(page[0].confiance, 1)
    elif len({v for _, v in avec_prix}) == 1:          # un seul prix lisible sur toute la capture
        lecture.prix_lu, lecture.confiance = avec_prix[0][1], round(avec_prix[0][0].confiance, 1)
    return lecture


def jaune(r, g, b):
    """Jaune des autocollants promotionnels (fond #FFCC00 et rayures plus claires)."""
    return r > 225 and 180 < g < 245 and b < 140


def zones_jaunes(image, limite_droite):
    """Rectangles (gauche, haut, droite, bas) des grandes taches jaunes situées sur la photo."""
    petite = image.convert("RGB").crop((0, 0, limite_droite, image.height))
    petite = petite.resize((max(1, petite.width // CASE), max(1, petite.height // CASE)), Image.Resampling.BOX)
    l, h = petite.size
    pixels = petite.load()
    masque = [[jaune(*pixels[x, y]) for x in range(l)] for y in range(h)]
    vues, zones = set(), []
    for y0 in range(h):
        for x0 in range(l):
            if not masque[y0][x0] or (x0, y0) in vues:
                continue
            pile, cases = [(x0, y0)], []                   # tache = cases jaunes voisines
            vues.add((x0, y0))
            while pile:
                x, y = pile.pop()
                cases.append((x, y))
                for vx, vy in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
                    if 0 <= vx < l and 0 <= vy < h and masque[vy][vx] and (vx, vy) not in vues:
                        vues.add((vx, vy))
                        pile.append((vx, vy))
            xs, ys = [c[0] for c in cases], [c[1] for c in cases]
            largeur, hauteur = max(xs) - min(xs) + 1, max(ys) - min(ys) + 1
            # un autocollant : plus large que haut, assez grand, rempli à moitié au moins (le texte fait des trous)
            if largeur >= 20 and 8 <= hauteur < largeur and len(cases) >= 0.45 * largeur * hauteur:
                zones.append((min(xs) * CASE, min(ys) * CASE, (max(xs) + 1) * CASE, (max(ys) + 1) * CASE))
    return zones


def texte_seul(cadre):
    """Garde seulement les pixels de la couleur du texte (noir) ; fond jaune, rayures et décor deviennent blancs.
    Les rayures qui traversent les chiffres faisaient lire 2 pour 9."""
    rgb = cadre.convert("RGB").tobytes()
    r0, g0, b0 = ENCRE
    gris = bytes(0 if abs(rgb[i] - r0) + abs(rgb[i + 1] - g0) + abs(rgb[i + 2] - b0) < 110 else 255
                 for i in range(0, len(rgb), 3))
    return Image.frombytes("L", cadre.size, gris)


def relire_bandeau(image, boite):
    """Recadrage sur le bandeau : on découpe la zone, on ne garde que le texte, on agrandit, on redresse, on relit.
    Rend (prix lu ou None, mot PROMO lu ?)."""
    gauche, haut, droite, bas = boite
    cadre = texte_seul(image.crop((max(0, gauche), max(0, haut), min(image.width, droite), min(image.height, bas))))
    cadre = cadre.resize((cadre.width * 2, cadre.height * 2), Image.Resampling.LANCZOS)
    lus, promo = [], False           # (confiance de Tesseract, prix) pour chaque angle essayé
    for angle in ANGLES:
        droit = cadre.rotate(angle, resample=Image.Resampling.BICUBIC, expand=True, fillcolor=255)
        for ligne in lignes_de(droit, config="--psm 6"):
            promo = promo or bool(RE_PROMO.search(ligne.texte))
            if trouve := RE_PRIX.search(ligne.texte):
                lus.append((ligne.confiance, valeur(trouve.group(1))))
                break
    return (max(lus)[1] if lus else None), promo      # l'angle où le texte est le plus net l'emporte


def lire(chemin, pretraitement="brut"):
    with Image.open(chemin) as image:
        image.load()
    lecture = interpreter(lignes_de(PRETRAITEMENTS[pretraitement](image)))
    if pretraitement == "recadrage":
        page = next((l for l in lecture.lignes if RE_LIGNE_PRIX.search(l.texte)), None)
        limite = page.gauche - 2 * page.hauteur if page else image.width // 2
        zones = zones_jaunes(image, limite) + ([lecture.zone_bandeau] if lecture.zone_bandeau else [])
        for boite in zones:
            prix, promo = relire_bandeau(image, boite)
            if prix:                     # la lecture du bandeau agrandi l'emporte sur la première lecture
                lecture.bandeau, lecture.prix_bandeau, lecture.prix_lu = True, prix, prix
                lecture.confiance = None
                break
            if promo:                    # bandeau vu, prix illisible : on ne se rabat pas sur le prix de la page
                lecture.bandeau, lecture.prix_lu = True, None
    return lecture
