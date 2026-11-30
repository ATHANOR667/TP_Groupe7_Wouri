"""Wikimedia Commons : images libres des trois villes, pour remplacer les photos d'origine inconnue.

1. API (Action API) : fichiers des catégories Douala, Yaoundé, Bafoussam, avec pour chacun l'adresse d'une
   miniature de 800 px au plus, l'empreinte SHA-1 et les métadonnées (licence, auteur, crédit).
   Les résultats arrivent par paquets : on suit « continue » jusqu'au dernier.
2. Seules les licences de la liste autorisée sont retenues (domaine public, CC0, CC BY, CC BY-SA).
3. Pour chaque image retenue, la mention de crédit est générée : auteur, licence, lien vers la page du fichier.

Toutes les requêtes passent par le client de la mission 1 (User-Agent Wikimedia, 3 au plus en même temps,
Retry-After ou 5 s minimum après un 429/503).
"""
import html
import re
from datetime import date

API = "https://commons.wikimedia.org/w/api.php"
CATEGORIES = {"Douala": "Category:Douala", "Yaoundé": "Category:Yaoundé", "Bafoussam": "Category:Bafoussam"}
LARGEUR_MAX = 800                 # sujet : miniatures d'au plus 800 px de large
# Wikimedia ne produit que des largeurs standard (… 330, 500, 960 …) : demander 800 donne une miniature
# de 960 px, et les tailles non standard sont fortement limitées. 500 = la plus grande standard <= 800.
LARGEUR_DEMANDEE = 500
PAR_PAQUET = 50
METADONNEES = "LicenseShortName|LicenseUrl|Artist|Credit|AttributionRequired|UsageTerms"

SCHEMA = """
CREATE TABLE IF NOT EXISTS commons (
    titre TEXT NOT NULL, jour TEXT NOT NULL,
    ville TEXT NOT NULL,
    page TEXT,                            -- page de description du fichier
    miniature TEXT, largeur INTEGER, hauteur INTEGER,
    sha1 TEXT,                            -- empreinte du fichier original, donnée par l'API
    licence TEXT, licence_url TEXT, auteur TEXT, attribution_requise INTEGER,
    retenue INTEGER NOT NULL,             -- 1 si la licence est dans la liste autorisée
    raison TEXT,                          -- pourquoi l'image n'est pas retenue
    mention TEXT,                         -- mention de crédit à afficher sous l'image
    PRIMARY KEY (titre, jour)
)"""


def texte_brut(valeur):
    """Les champs Artist et Credit contiennent du HTML : on garde le texte lisible."""
    sans_balises = re.sub(r"<[^>]+>", " ", valeur or "")
    return re.sub(r"\s+", " ", html.unescape(sans_balises)).strip()


def licence_autorisee(licence):
    """Domaine public, CC0, CC BY, CC BY-SA (toutes versions) ; jamais NC (non commercial) ni ND (pas de modification)."""
    nom = (licence or "").strip().lower()
    if re.search(r"\b(nc|nd)\b", nom.replace("-", " ")):
        return False
    return bool(re.fullmatch(r"(public domain|pd(-\S+)?|cc0( 1\.0)?|cc[ -]by([ -]sa)?([ -]\d(\.\d)?)?( [a-z]{2,})?)", nom))


def largeur_dans_l_adresse(url):
    """…/960px-Nom.jpg -> 960 (0 si l'adresse ne l'indique pas)."""
    trouve = re.search(r"/(\d+)px-[^/]*$", (url or "").split("?")[0])
    return int(trouve.group(1)) if trouve else 0


def mention(auteur, licence, page):
    return f"Photo : {auteur or 'auteur inconnu'}, licence {licence}, via Wikimedia Commons ({page})"


async def fichiers_de_categorie(client, categorie):
    """Tous les fichiers d'une catégorie, paquet après paquet (continuation)."""
    parametres = {
        "action": "query", "format": "json", "formatversion": "2",
        "generator": "categorymembers", "gcmtitle": categorie, "gcmtype": "file", "gcmlimit": str(PAR_PAQUET),
        "prop": "imageinfo", "iiprop": "url|sha1|size|mime|extmetadata",
        "iiurlwidth": str(LARGEUR_DEMANDEE), "iiextmetadatafilter": METADONNEES,
    }
    fichiers, paquets = [], 0
    while True:
        reponse = await client.get(API, params=parametres)
        reponse.raise_for_status()
        donnees = reponse.json()
        paquets += 1
        fichiers.extend(donnees.get("query", {}).get("pages", []))
        if "continue" not in donnees:                       # dernier paquet
            return fichiers, paquets
        parametres = {**parametres, **donnees["continue"]}  # gcmcontinue / iicontinue : la suite


def decrire(fichier, ville):
    """Fiche d'un fichier Commons : licence, auteur, miniature, et décision (retenu ou non)."""
    info = (fichier.get("imageinfo") or [{}])[0]
    meta = {cle: valeur.get("value") for cle, valeur in info.get("extmetadata", {}).items()}
    licence = texte_brut(meta.get("LicenseShortName"))
    auteur = texte_brut(meta.get("Artist")) or texte_brut(meta.get("Credit"))
    fiche = {
        "titre": fichier.get("title"), "ville": ville, "page": info.get("descriptionurl"),
        "miniature": info.get("thumburl"), "largeur": info.get("thumbwidth"), "hauteur": info.get("thumbheight"),
        "sha1": info.get("sha1"), "mime": info.get("mime"),
        "licence": licence, "licence_url": meta.get("LicenseUrl"), "auteur": auteur,
        "attribution_requise": None if meta.get("AttributionRequired") is None
        else int(str(meta.get("AttributionRequired")).lower() == "true"),
    }
    if not str(fiche["mime"] or "").startswith("image/"):
        raison = f"pas une image ({fiche['mime']})"
    elif not licence_autorisee(licence):
        raison = f"licence non autorisée : {licence or 'inconnue'}"
    elif not fiche["miniature"] or max(fiche["largeur"] or 0, largeur_dans_l_adresse(fiche["miniature"])) > LARGEUR_MAX:
        raison = "pas de miniature de 800 px au plus"
    else:
        raison = None
    fiche["retenue"] = raison is None
    fiche["raison"] = raison
    fiche["mention"] = mention(auteur, licence, fiche["page"]) if raison is None else None
    return fiche


async def explorer(client, connexion, jour=None):
    """Interroge les trois catégories et enregistre chaque fichier (retenu ou non) dans la table commons."""
    jour = jour or date.today().isoformat()
    connexion.execute(SCHEMA)
    fiches, paquets = [], 0
    for ville, categorie in CATEGORIES.items():
        fichiers, n = await fichiers_de_categorie(client, categorie)
        paquets += n
        fiches.extend(decrire(f, ville) for f in fichiers)
    for f in fiches:
        connexion.execute(
            "INSERT OR REPLACE INTO commons (titre, jour, ville, page, miniature, largeur, hauteur, sha1, licence, "
            "licence_url, auteur, attribution_requise, retenue, raison, mention) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (f["titre"], jour, f["ville"], f["page"], f["miniature"], f["largeur"], f["hauteur"], f["sha1"],
             f["licence"], f["licence_url"], f["auteur"], f["attribution_requise"], int(f["retenue"]), f["raison"],
             f["mention"]))
    connexion.commit()
    return fiches, paquets
