# Vigie Wouri Marketplace

TP de groupe du module Scraping (M1, 2026-2027), groupe G07.

La Vigie surveille la place de marché Wouri. Chaque jour, elle relève les annonces des libraires partenaires, fait une capture de chaque fiche telle que l'acheteur la voit et télécharge les photos. Elle lit ensuite le prix affiché sur les captures et le compare au prix saisi. Elle signale enfin les annonces dont le prix ne correspond pas et celles qui reprennent la photo d'une autre annonce.

Le site n'est jamais modifié et la Vigie ne lit aucun de ses fichiers. Tout passe par HTTP ou par un navigateur piloté, en respectant le robots.txt.

## Installation

Il faut Python (le projet est développé et testé avec la version 3.14) et Tesseract avec le français :

```bash
sudo dnf install tesseract tesseract-langpack-fra      # Debian/Ubuntu : apt install tesseract-ocr tesseract-ocr-fra
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
playwright install chromium
```

Copier ensuite `.env.example` en `.env`, le remplir, puis le protéger avec `chmod 600 .env`. Il contient l'adresse du site, le code du groupe, le mot de passe de l'espace partenaire et un courriel de contact. Le courriel apparaît dans le User-Agent envoyé à Wouri et à Wikimedia. Le fichier `.env` n'est pas versionné.

## Lancer la Vigie

```bash
python vigie.py
```

Cette commande enchaîne la collecte, les captures, les téléchargements et la lecture des captures, puis écrit le rapport dans `donnees/rapports/`. Si une étape échoue, l'échec est noté et les étapes suivantes tournent quand même. La sortie de chaque étape est gardée dans `donnees/journaux/`. Une exécution complète prend une trentaine de minutes, surtout à cause du délai d'une seconde entre deux requêtes demandé par le robots.txt.

Pour lancer une partie seulement : `python vigie.py --etapes lecture` lance une seule étape, et `python vigie.py --etapes`, sans rien derrière, produit seulement le rapport.

Chaque mission peut aussi se lancer seule :

| Script | Ce qu'il fait |
|---|---|
| `mission1_verification.py` | vérifie le client HTTP (robots.txt, délais, journal des requêtes) |
| `mission2_collecte.py` | collecte les annonces, les partenaires, les photos et les jetons (Scrapy) |
| `mission3_captures.py` | fait la capture des fiches (Playwright) et lit les statistiques de l'espace partenaire |
| `mission4_images.py` | télécharge les photos, calcule les empreintes et lit l'EXIF ; cherche des images libres sur Wikimedia Commons |
| `mission5_lecture.py` | lit les prix par OCR, les compare aux prix saisis, cherche les photos copiées |

Toutes les données vont dans `donnees/vigie.sqlite`. Relancer le même jour met à jour les lignes du jour sans créer de doublons.

## Organisation du code

```
commun/      client HTTP partagé, configuration, robots.txt, limites de débit, base SQLite
mission2/    spider Scrapy, modèles Pydantic, pipelines
mission3/    navigateur, captures, espace partenaire
mission4/    téléchargeur, empreintes et EXIF, Wikimedia Commons
mission5/    OCR, vérifications, photos copiées, échantillon de référence
mission6/    enchaînement des étapes, rapport
tests/       tests sans le site, à partir de pages et de captures enregistrées
```

Toutes les requêtes passent par `commun/client.py`, y compris celles de Scrapy et du navigateur. Le client applique les règles de politesse :
- il lit le robots.txt avant tout et refuse les adresses interdites ;
- il attend une seconde entre deux requêtes vers Wouri et n'en envoie qu'une à la fois ;
- il en envoie au plus trois en parallèle vers Wikimedia ;
- après un 429 ou un 503, il respecte le `Retry-After`.

Chaque requête est notée dans la table `requetes`.

## Quelques choix

- **Une seule taille par photo.** Le site propose chaque photo en 400, 800 et 1200 px. Ce sont les mêmes images avec les mêmes métadonnées, donc seule la 1200 px est téléchargée. Ça fait trois fois moins de requêtes. Les relances envoient `If-None-Match` : une photo inchangée revient en 304 et n'est pas retéléchargée.
- **Lecture des bandeaux.** Sur les captures brutes, Tesseract rate une partie des bandeaux promotionnels : ils sont inclinés, rayés et posés sur des photos chargées. Le prétraitement retenu repère les zones jaunes, ne garde que la couleur du texte, essaie plusieurs angles et garde la lecture la plus sûre. Si un bandeau est vu mais que son prix ne se lit pas, l'annonce est marquée illisible. On ne reprend pas le prix de la page à la place.
- **Photos copiées.** Elles sont repérées par une empreinte dHash de 64 bits. Le seuil de 5 bits a été choisi en regardant les vraies distances : jusqu'à 5, c'est la même photo ; à partir de 7, ce sont des couvertures différentes.
- **Wikimedia Commons.** Seules les licences domaine public, CC0, CC BY et CC BY-SA sont gardées, avec la mention de crédit. Les miniatures sont demandées en 500 px, une largeur standard chez Wikimedia (les autres largeurs sont limitées).

## Évaluation de l'OCR

`mission5/reference.csv` contient 30 annonces dont le prix affiché a été relevé à la main sur les captures : 15 avec un bandeau, 15 sans. `mission5_lecture.py` essaie quatre prétraitements sur cet échantillon et garde le meilleur :

| Prétraitement | Prix bien lus | Temps par capture |
|---|---|---|
| brut | 27 / 30 | 0,32 s |
| agrandissement | 28 / 30 | 0,43 s |
| binarisation | 29 / 30 | 0,31 s |
| recadrage sur le bandeau | **30 / 30** | 0,80 s |

Mesuré le 30/11/2026, avec 4 lectures en parallèle.

## Tests

```bash
python -m pytest
```

Les tests n'ont besoin ni du site ni d'Internet. Ils utilisent un faux site (`http://wouri.test`), des pages et deux captures enregistrées dans `tests/donnees/`. Les tests d'OCR sont sautés si Tesseract n'est pas installé.
