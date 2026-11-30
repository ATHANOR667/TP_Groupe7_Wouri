"""Réglages Scrapy de la mission 2.

Toutes les règles de politesse sont appliquées UNE seule fois, par le module commun (mission 1),
au travers du gestionnaire de téléchargement GestionnaireVigie. Les mécanismes équivalents de
Scrapy sont donc désactivés, sinon ils s'ajouteraient (double délai, double reprise…).
"""
BOT_NAME = "vigie"
SPIDER_MODULES = ["mission2.spiders"]
NEWSPIDER_MODULE = "mission2.spiders"

# Chaque requête passe par commun/client.py (option B).
DOWNLOAD_HANDLERS = {
    "http": "mission2.telechargement.GestionnaireVigie",
    "https": "mission2.telechargement.GestionnaireVigie",
}

# Déjà assurés par le module commun, et testés dans tests/test_client.py :
ROBOTSTXT_OBEY = False          # robots.txt lu avant la première requête, adresses interdites refusées
DOWNLOAD_DELAY = 0              # Crawl-delay appliqué par commun/limites.py
AUTOTHROTTLE_ENABLED = False
RETRY_ENABLED = False           # reprises après 429/503 (Retry-After) et erreurs réseau faites par le client
COOKIES_ENABLED = False         # cookies conservés par le client httpx2

# Cohérent avec le client : une requête à la fois vers Wouri (les autres attendent leur tour).
CONCURRENT_REQUESTS_PER_DOMAIN = 1

TELNETCONSOLE_ENABLED = False
LOG_LEVEL = "INFO"
FEED_EXPORT_ENCODING = "utf-8"

# Étape 4 : validation Pydantic (rejets journalisés), puis enregistrement SQLite.
ITEM_PIPELINES = {
    "mission2.pipelines.ValidationPipeline": 100,
    "mission2.pipelines.SQLitePipeline": 200,
}
