"""Rapport HTML d'une exécution de la Vigie, lisible dans un navigateur, sans réseau.

Il présente :
  - les étapes de l'exécution (statut, durée) ;
  - le nombre d'annonces, de captures et d'images traitées ;
  - les annonces signalées, avec leur capture ;
  - les photos qui contiennent une position GPS ;
  - les images de Commons retenues, avec leur mention de crédit ;
  - les erreurs de l'exécution (étapes en échec, requêtes sans réponse ou en erreur, images refusées,
    éléments rejetés à la validation, prix illisibles).
Les données (annonces, captures, vérifications) sont celles du dernier jour présent en base ; les erreurs et
les images sont celles de cette exécution (depuis son lancement).
"""
import html
import os
from collections import Counter
from pathlib import Path

from commun.base import DONNEES
from commun.config import RACINE
from mission5.verification import Statut
from mission6.orchestre import StatutEtape, fin_du_journal

DOSSIER = DONNEES / "rapports"

STYLE = """
body { font-family: system-ui, sans-serif; margin: 2rem auto; max-width: 1150px; color: #1b2a4a; padding: 0 1rem; }
h1 { margin-bottom: .2rem; } h2 { margin-top: 2.5rem; border-bottom: 2px solid #e3e7ef; padding-bottom: .3rem; }
.sous-titre { color: #5b6780; margin-top: 0; }
table { border-collapse: collapse; width: 100%; margin: .8rem 0; font-size: .92rem; }
th, td { text-align: left; padding: .45rem .6rem; border-bottom: 1px solid #e3e7ef; vertical-align: top; }
th { background: #f4f6fa; }
.chiffres { display: flex; flex-wrap: wrap; gap: .8rem; }
.chiffre { background: #f4f6fa; border-radius: 8px; padding: .7rem 1rem; min-width: 150px; }
.chiffre b { display: block; font-size: 1.6rem; }
.badge { border-radius: 999px; padding: .1rem .55rem; font-size: .8rem; font-weight: 600; white-space: nowrap; }
.succes { background: #dff3e4; color: #1d6b34; } .danger { background: #fbe0e0; color: #9b1c1c; }
.attention { background: #fff1cc; color: #7a5600; } .info { background: #e0ecfb; color: #1e4f91; }
img.capture { width: 320px; border: 1px solid #e3e7ef; border-radius: 4px; }
img.miniature { width: 180px; border-radius: 4px; }
pre { background: #f4f6fa; padding: .6rem; overflow-x: auto; font-size: .8rem; max-height: 16rem; }
.vide { color: #5b6780; font-style: italic; }
"""


def e(valeur):
    return html.escape("" if valeur is None else str(valeur))


def badge(enum):
    return f'<span class="badge {enum.color()}">{e(enum.label())}</span>'


def lien(chemin, dossier):
    """Adresse relative d'un fichier local depuis le dossier du rapport (le rapport reste déplaçable avec donnees/)."""
    chemin = Path(chemin)
    chemin = chemin if chemin.is_absolute() else RACINE / chemin
    return e(Path(os.path.relpath(chemin, dossier)).as_posix())


def fcfa(montant):
    return "—" if montant is None else f"{montant:,}".replace(",", " ") + " FCFA"


def tableau(entetes, lignes, vide="Aucun."):
    if not lignes:
        return f'<p class="vide">{e(vide)}</p>'
    tete = "".join(f"<th>{e(t)}</th>" for t in entetes)
    corps = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in ligne) + "</tr>" for ligne in lignes)
    return f"<table><thead><tr>{tete}</tr></thead><tbody>{corps}</tbody></table>"


def dernier_jour(connexion, table, colonne="jour"):
    try:
        return connexion.execute(f"SELECT MAX({colonne}) FROM {table}").fetchone()[0]
    except Exception:          # table absente : l'étape n'a encore jamais tourné
        return None


def requete(connexion, sql, *parametres):
    try:
        return connexion.execute(sql, parametres).fetchall()
    except Exception:
        return []


def collecter(connexion, execution, debut):
    """Tout ce que le rapport affiche, tiré de la base."""
    jour_annonces = dernier_jour(connexion, "annonces")
    jour_captures = dernier_jour(connexion, "captures")
    jour_verif = dernier_jour(connexion, "verifications")
    jour_commons = dernier_jour(connexion, "commons")
    d = {"execution": execution, "debut": debut, "jour_annonces": jour_annonces,
         "jour_captures": jour_captures, "jour_verifications": jour_verif}
    d["etapes"] = requete(connexion, "SELECT etape, description, statut, duree_s, code, journal FROM executions "
                                     "WHERE execution = ? ORDER BY debut", execution)
    d["nb_annonces"] = (requete(connexion, "SELECT COUNT(*) FROM annonces WHERE jour = ?", jour_annonces) or [[0]])[0][0]
    d["nb_partenaires"] = (requete(connexion, "SELECT COUNT(*) FROM partenaires WHERE jour = ?",
                                   dernier_jour(connexion, "partenaires")) or [[0]])[0][0]
    d["captures"] = (requete(connexion, "SELECT COUNT(*), COALESCE(SUM(complete), 0) FROM captures WHERE jour = ?",
                             jour_captures) or [(0, 0)])[0]
    d["images"] = requete(connexion, "SELECT source, statut, COUNT(*), COALESCE(SUM(octets), 0) FROM images "
                                     "WHERE verifiee_le >= ? GROUP BY source, statut ORDER BY source, statut", debut)
    d["verifications"] = Counter(dict(requete(
        connexion, "SELECT statut, COUNT(*) FROM verifications WHERE jour = ? GROUP BY statut", jour_verif)))
    d["signalees"] = requete(connexion, """
        SELECT v.annonce, a.titre, a.partenaire_nom, a.ville, v.motif, v.prix_saisi, v.prix_lu, v.ecart,
               v.photo_proche, v.capture, v.statut
        FROM verifications v LEFT JOIN annonces a ON a.id = v.annonce AND a.jour = ?
        WHERE v.jour = ? AND v.statut != 'conforme'
        ORDER BY COALESCE(v.motif, '') LIKE '%prix%' DESC, v.statut DESC, v.annonce""", jour_annonces, jour_verif)
    d["paires"] = requete(connexion, "SELECT annonce_a, annonce_b, distance, identiques FROM photos_proches "
                                     "WHERE jour = ? ORDER BY distance, annonce_a", jour_verif)
    d["gps"] = requete(connexion, """
        SELECT i.annonce, a.partenaire_nom, a.ville, i.latitude, i.longitude, i.marque, i.modele, i.date_prise, i.chemin
        FROM images i LEFT JOIN annonces a ON a.id = i.annonce AND a.jour = ?
        WHERE i.source = 'wouri' AND i.latitude IS NOT NULL AND i.statut IN ('telechargee', 'inchangee')
        ORDER BY a.partenaire_nom, i.annonce""", jour_annonces)
    d["commons_retenues"] = (requete(connexion, "SELECT COUNT(*) FROM commons WHERE jour = ? AND retenue = 1",
                                     jour_commons) or [[0]])[0][0]
    d["commons"] = requete(connexion, """
        SELECT c.ville, c.titre, c.page, c.mention, i.chemin
        FROM commons c JOIN images i ON i.url = c.miniature AND i.statut IN ('telechargee', 'inchangee')
        WHERE c.jour = ? AND c.retenue = 1 ORDER BY c.ville, c.titre""", jour_commons)
    d["requetes_erreur"] = requete(connexion, """
        SELECT source, COALESCE(CAST(statut AS TEXT), 'sans réponse'), COUNT(*), MIN(url) FROM requetes
        WHERE date >= ? AND (statut IS NULL OR statut >= 400) GROUP BY source, statut ORDER BY COUNT(*) DESC""", debut)
    d["nb_requetes"] = (requete(connexion, "SELECT COUNT(*) FROM requetes WHERE date >= ?", debut) or [[0]])[0][0]
    d["images_erreur"] = requete(connexion, "SELECT source, statut, url, detail FROM images WHERE verifiee_le >= ? "
                                            "AND statut IN ('erreur', 'refusee') ORDER BY source, url", debut)
    d["rejets"] = requete(connexion, "SELECT type, cle, erreurs FROM rejets WHERE horodatage >= ? ORDER BY type, cle",
                          debut)
    return d


def rendre(d, dossier):
    """Page HTML complète."""
    morceaux = [f"""<!DOCTYPE html><html lang="fr"><head><meta charset="utf-8">
<title>Vigie Wouri : rapport du {e(d['execution'])}</title><style>{STYLE}</style></head><body>
<h1>Vigie Wouri Marketplace</h1>
<p class="sous-titre">Exécution lancée le {e(d['debut'].replace('T', ' à '))} · annonces du {e(d['jour_annonces'])}
· captures du {e(d['jour_captures'])}</p>"""]

    # --- étapes
    lignes = []
    for etape, description, statut, duree, code, journal_etape in d["etapes"]:
        lignes.append([e(etape), e(description), badge(StatutEtape(statut)), f"{duree:.0f} s",
                       e("—" if code is None else code), f"<code>{e(journal_etape)}</code>"])
    morceaux.append("<h2>Étapes</h2>" + tableau(["Étape", "Rôle", "Statut", "Durée", "Code", "Journal"], lignes,
                                                 "Aucune étape lancée (rapport seul)."))

    # --- chiffres
    images = Counter()
    for source, statut, n, _ in d["images"]:
        images[source] += n
    v = d["verifications"]
    chiffres = [("Annonces collectées", d["nb_annonces"]), ("Partenaires", d["nb_partenaires"]),
                ("Captures", f"{d['captures'][0]} <small>({d['captures'][1]} complètes)</small>"),
                ("Photos d'annonces vérifiées", images["wouri"]), ("Images Commons vérifiées", images["commons"]),
                ("Requêtes envoyées", d["nb_requetes"]),
                ("Annonces signalées", v[Statut.SUSPECT.value]), ("Prix illisibles", v[Statut.ILLISIBLE.value])]
    morceaux.append("<h2>En chiffres</h2><div class='chiffres'>" + "".join(
        f"<div class='chiffre'><b>{valeur}</b>{e(nom)}</div>" for nom, valeur in chiffres) + "</div>")
    morceaux.append(tableau(["Source", "Statut", "Images", "Octets reçus"],
                            [[e(s), e(st), e(n), e(f"{o / 1e6:.1f} Mo")] for s, st, n, o in d["images"]],
                            "Aucune image vérifiée par cette exécution."))

    # --- annonces signalées
    lignes = []
    for (annonce, titre, partenaire, ville, motif, saisi, lu, ecart, proche, capture, statut) in d["signalees"]:
        details = []
        if motif and "prix" in motif:
            details.append(f"Prix saisi {fcfa(saisi)}, l'acheteur voit <b>{fcfa(lu)}</b> (écart {ecart:+,} FCFA)"
                           .replace(",", " "))
        if motif and "photo" in motif:
            details.append(f"Photo presque identique à celle de {e(proche)}")
        if statut == Statut.ILLISIBLE.value:
            details.append("Prix illisible sur la capture : à vérifier à la main")
        image = f'<a href="{lien(capture, dossier)}"><img class="capture" loading="lazy" src="{lien(capture, dossier)}" ' \
                f'alt="capture {e(annonce)}"></a>' if capture else ""
        lignes.append([f"<b>{e(annonce)}</b><br>{e(titre)}", f"{e(partenaire)}<br><small>{e(ville)}</small>",
                       badge(Statut(statut)), "<br>".join(details), image])
    morceaux.append(f"<h2>Annonces signalées ({len(lignes)})</h2>"
                    f"<p>Vérifications du {e(d['jour_verifications'])}.</p>"
                    + tableau(["Annonce", "Partenaire", "Statut", "Motif", "Capture"], lignes,
                              "Aucune annonce signalée."))
    if d["paires"]:
        morceaux.append("<p>Paires de photos presque identiques : " + ", ".join(
            f"{e(a)} / {e(b)} ({'copie exacte' if ident else f'{dist} bits'})" for a, b, dist, ident in d["paires"])
            + ".</p>")

    # --- GPS
    lignes = [[e(annonce), e(partenaire), e(ville), e(f"{lat:.5f}"), e(f"{lon:.5f}"),
               e(" ".join(x for x in (marque, modele) if x) or "—"), e(date_prise),
               f'<a href="https://www.openstreetmap.org/?mlat={lat}&amp;mlon={lon}#map=17/{lat}/{lon}">carte</a>']
              for annonce, partenaire, ville, lat, lon, marque, modele, date_prise, _ in d["gps"]]
    morceaux.append(f"<h2>Photos contenant une position GPS ({len(lignes)})</h2>"
                    "<p>Ces photos révèlent l'endroit de la prise de vue : leurs métadonnées doivent être retirées "
                    "avant republication.</p>"
                    + tableau(["Annonce", "Partenaire", "Ville", "Latitude", "Longitude", "Appareil", "Prise le", ""],
                              lignes, "Aucune photo avec position GPS."))

    # --- Commons
    lignes = [[f'<img class="miniature" loading="lazy" src="{lien(chemin, dossier)}" alt="{e(titre)}">',
               e(ville), f'<a href="{e(page)}">{e(titre)}</a>', e(mention)]
              for ville, titre, page, mention, chemin in d["commons"]]
    morceaux.append(f"<h2>Images libres de Wikimedia Commons ({len(lignes)} téléchargées, "
                    f"{d['commons_retenues']} retenues)</h2>"
                    "<p>Licences autorisées seulement (domaine public, CC0, CC BY, CC BY-SA). La mention de crédit "
                    "doit accompagner l'image.</p>"
                    + tableau(["Image", "Ville", "Fichier", "Mention de crédit"], lignes, "Aucune image retenue."))

    # --- erreurs
    morceaux.append("<h2>Erreurs de l'exécution</h2>")
    echecs = [(etape, statut, journal_etape) for etape, _, statut, _, _, journal_etape in d["etapes"]
              if statut != StatutEtape.REUSSIE.value]
    if echecs:
        for etape, statut, journal_etape in echecs:
            morceaux.append(f"<h3>Étape {e(etape)} {badge(StatutEtape(statut))}</h3>"
                            f"<pre>{e(fin_du_journal(journal_etape))}</pre>")
    else:
        morceaux.append('<p class="vide">Toutes les étapes ont réussi.</p>')
    morceaux.append("<h3>Requêtes sans réponse ou en erreur</h3>" + tableau(
        ["Source", "Statut", "Nombre", "Exemple"],
        [[e(s), e(st), e(n), f"<code>{e(url)}</code>"] for s, st, n, url in d["requetes_erreur"]]))
    morceaux.append("<h3>Images refusées ou en erreur</h3>" + tableau(
        ["Source", "Statut", "Adresse", "Raison"],
        [[e(s), e(st), f"<code>{e(url)}</code>", e(detail)] for s, st, url, detail in d["images_erreur"][:100]]))
    if len(d["images_erreur"]) > 100:
        morceaux.append(f"<p>… et {len(d['images_erreur']) - 100} autres (table images).</p>")
    morceaux.append("<h3>Éléments rejetés à la validation</h3>" + tableau(
        ["Type", "Clé", "Erreurs"], [[e(t), e(c), e(err)] for t, c, err in d["rejets"]]))
    morceaux.append("</body></html>")
    return "\n".join(morceaux)


def generer(connexion, execution, debut, dossier=DOSSIER):
    """Écrit donnees/rapports/rapport-<exécution>.html et rend son chemin."""
    dossier.mkdir(parents=True, exist_ok=True)
    chemin = dossier / f"rapport-{execution}.html"
    chemin.write_text(rendre(collecter(connexion, execution, debut), dossier), encoding="utf-8")
    return chemin
