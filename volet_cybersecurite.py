"""Point d'entrée du Volet Cybersécurité : images à risque (GPS/EXIF) et robot du 14 novembre."""
import httpx2

from commun.config import charger_config
from cybersecurite.analyse_log import (
    analyser_journal,
    detecter_robots_malveillants,
    telecharger_journal_14_novembre,
)
from cybersecurite.exif_gps import lister_photos_gps


def main():
    cfg = charger_config()

    print("=== 1. Photos contenant une position GPS ===")
    photos_gps = lister_photos_gps()
    print(f"Total : {len(photos_gps)} photo(s) avec coordonnées GPS\n")
    print("| Annonce | Partenaire | Latitude | Longitude | Appareil |")
    print("| --- | --- | --- | --- | --- |")
    for p in photos_gps:
        print(
            f"| {p['annonce']} | {p['partenaire']} | {p['latitude']} | {p['longitude']} | {p['appareil']} |"
        )

    print("\n=== 2. Analyse du journal du 14 novembre 2026 ===")
    with httpx2.Client(base_url=cfg.wouri_url, headers={"User-Agent": cfg.ua_wouri}) as c:
        robots_txt = c.get("/robots.txt").text

    journal_txt = telecharger_journal_14_novembre(cfg)
    stats = analyser_journal(journal_txt, texte_robots=robots_txt)
    robots_detectes = detecter_robots_malveillants(stats)

    print(f"Clients distincts analysés : {len(stats)}")
    print(f"Robot(s) malveillant(s) détecté(s) : {len(robots_detectes)}\n")
    for r in robots_detectes:
        print(f"- Adresse IP : {r['ip']}")
        print(f"- User-Agent : {r['user_agent']}")
        print(f"- Nombre de requêtes : {r['nb_requetes']}")
        print(f"- Débit maximal par minute : {r['debit_max_minute']} req/min")
        print(f"- Part des requêtes sur des images : {r['part_images_pct']} % ({r['nb_images']}/{r['nb_requetes']})")
        print(f"- Adresses interdites par robots.txt demandées : {r['nb_interdites_robots']}")


if __name__ == "__main__":
    main()
