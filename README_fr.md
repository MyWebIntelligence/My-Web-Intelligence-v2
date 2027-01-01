# My Web Intelligence (MyWI)

[![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.18376428.svg)](https://doi.org/10.5281/zenodo.18376428)

DÉPÔT PRINCIPAL (VITRINE)

Ceci est le point d'entrée principal de My Web Intelligence.
Page d'accueil de l'organisation : https://github.com/MyWebIntelligence

MyWebIntelligence (MWI) est un outil de recherche reproductible pour les méthodes numériques en sciences sociales et en sciences de la communication. Il couvre : la collecte de corpus, la qualification (assistée par le TAL/LLM, mais auditable), l'analyse socio-sémantique et de réseau, et les exports pour la réplication (CSV/JSON/GEXF). MWI est un outil écrit en Python qui range un corpus dans un fichier SQLite ou, à votre choix, dans un serveur PostgreSQL ([Corpus PostgreSQL](#corpus-postgresql)).

Pour parcourir la base de données, un outil comme [SQLiteBrowser](https://sqlitebrowser.org/) peut être très utile.

Version anglaise : [README.md](README.md)

## Table des matières

- [Fonctionnalités](#fonctionnalités)
- [Tutoriels](#tutoriels)
- [Installation](#installation)
  - [Démarrage rapide : Docker Compose (recommandé)](#démarrage-rapide--docker-compose-recommandé)
  - [Docker manuel (avancé)](#docker-manuel-avancé)
  - [Installation locale](#installation-locale)
  - [Scripts utiles](#scripts-utiles)
- [Utilisation](#utilisation)
  - [Notes générales](#notes-générales)
  - [Gestion des lands](#gestion-des-lands)
    - [1. Créer un nouveau land](#1-créer-un-nouveau-land)
    - [2. Lister les lands créés](#2-lister-les-lands-créés)
    - [3. Ajouter des termes à un land](#3-ajouter-des-termes-à-un-land)
    - [4. Ajouter des URLs à un land](#4-ajouter-des-urls-à-un-land)
    - [5. Récupérer des URLs via SerpAPI (Google)](#5-récupérer-des-urls-via-serpapi-google)
    - [6. Routeur de recherche multi-API](#6-routeur-de-recherche-multi-api)
    - [7. Supprimer un land ou des expressions](#7-supprimer-un-land-ou-des-expressions)
  - [Lands multilingues](#lands-multilingues)
  - [Collecte de données](#collecte-de-données)
    - [1. Crawler les URLs du land](#1-crawler-les-urls-du-land)
    - [2. Récupérer le contenu lisible (pipeline Mercury Parser)](#2-récupérer-le-contenu-lisible-pipeline-mercury-parser)
    - [3. Capturer les métriques SEO Rank](#3-capturer-les-métriques-seo-rank)
    - [4. Analyse des médias](#4-analyse-des-médias)
    - [5. Crawler les domaines](#5-crawler-les-domaines)
  - [Exporter les données](#exporter-les-données)
    - [1. Exporter les données d'un land](#1-exporter-les-données-dun-land)
    - [2. Exporter les données des tags](#2-exporter-les-données-des-tags)
  - [Mettre à jour les domaines depuis les réglages d'heuristiques](#mettre-à-jour-les-domaines-depuis-les-réglages-dheuristiques)
  - [Pipeline de consolidation des lands](#pipeline-de-consolidation-des-lands)
  - [Pipeline de normalisation des URLs](#pipeline-de-normalisation-des-urls)
  - [Tests](#tests)
- [Embeddings & pseudolinks (guide utilisateur)](#embeddings--pseudolinks-guide-utilisateur)
  - [Objectif](#objectif)
  - [Pré-requis & installation](#pré-requis--installation)
  - [Modèles](#modèles)
  - [Réglages (référence des clés)](#réglages-référence-des-clés)
  - [Commandes & paramètres](#commandes--paramètres)
  - [Dépannage & précautions](#dépannage--précautions)
  - [Bonnes pratiques — performance](#bonnes-pratiques--performance)
  - [Choix du modèle et replis](#choix-du-modèle-et-replis)
  - [Progression & logs](#progression--logs)
  - [Méthodes de similarité](#méthodes-de-similarité)
  - [Choisir le backend ANN (FAISS)](#choisir-le-backend-ann-faiss)
  - [Similarité à grande échelle (lands volumineux)](#similarité-à-grande-échelle-lands-volumineux)
  - [Relations NLI (ANN + cross-encoder)](#relations-nli-ann--cross-encoder)
- [Dépannage & réparation](#dépannage--réparation)
  - [Garder le schéma de base à jour](#garder-le-schéma-de-base-à-jour)
  - [Réparer l'attribution des domaines archive.org](#réparer-lattribution-des-domaines-archiveorg)
  - [Corpus PostgreSQL](#corpus-postgresql)
  - [Récupération SQLite](#récupération-sqlite)
- [Pour les développeurs](#pour-les-développeurs)
  - [Architecture & fonctionnement interne](#architecture--fonctionnement-interne)
    - [Structure des fichiers & flux](#structure-des-fichiers--flux)
    - [Schéma de données (via Peewee)](#schéma-de-données-via-peewee)
    - [Workflows principaux](#workflows-principaux)
    - [Notes d'implémentation](#notes-dimplémentation)
    - [Réglages](#réglages)
    - [Tests (vue développeur)](#tests-vue-développeur)
    - [Extension](#extension)
  - [Contrat d'appel par sous-processus](#contrat-dappel-par-sous-processus)
- [Licence](#licence)

## Fonctionnalités

*   **Création et gestion des lands** : organisez votre recherche en « lands », des collections thématiques de termes et d'URLs.
*   **Routeur de recherche multi-API** : collectez des URLs de départ auprès de cinq fournisseurs au plus (SearXNG auto-hébergé, Brave, Serper, SerpAPI, Tavily) avec les stratégies `fallback` ou `parallel`, et un journal complet par requête pour la reproductibilité (JOSS). Voir [`docs/search_router.md`](docs/search_router.md).
*   **Crawl web** : crawlez les URLs associées à vos lands pour recueillir le contenu des pages web.
*   **Extraction de contenu** : traitez les pages crawlées pour en extraire le contenu lisible.
*   **Enrichissement SEO Rank** : interrogez l'API SEO Rank pour chaque expression et conservez la réponse JSON brute à côté de l'URL.
*   **Embeddings & pseudolinks** : embeddings au niveau du paragraphe, similarité sémantique et export CSV de « pseudolinks » entre paragraphes sémantiquement proches d'une page à l'autre.
*   **Analyse et filtrage des médias** : extraction et analyse automatiques des images, des vidéos et de l'audio. Extrait les métadonnées (dimensions, taille, format, couleurs dominantes, EXIF), permet un filtrage et une suppression intelligents, la détection des doublons et un traitement asynchrone par lots.
*   **Détection améliorée des médias** : détecte les fichiers médias dont l'extension est en majuscules comme en minuscules (.JPG, .jpg, .PNG, .png, etc.).
*   **Médias du texte seulement** : un média est enregistré quand le texte extrait de la page le cite, images à chargement différé comprises ; les menus, logos, publicités et vignettes d'autres articles ne le sont pas.
*   **Analyse des domaines** : recueillez des informations sur les domaines rencontrés pendant le crawl.
*   **Export des données** : exportez les données collectées dans divers formats (CSV, GEXF, corpus brut) pour une analyse ultérieure.
*   **Analyse par tags** : exportez des matrices de tags et leur contenu pour approfondir l'analyse.

## Tutoriels

*   [`docs/mwi_tutorial.ipynb`](docs/mwi_tutorial.ipynb) — un projet de recherche complet de A à Z (création du land, amorçage multi-moteurs, crawl borné en profondeur, normalisation d'URL, extraction du contenu lisible, qualification, enrichissements, exports), avec un audit SQL après chaque étape. Ouvrez-le avec `uv run --with jupyter --with pandas jupyter lab docs/mwi_tutorial.ipynb` (dépendances propres au notebook, non installées par `uv sync`).
*   [`docs/mwi_tutorial_install.md`](docs/mwi_tutorial_install.md) — installation pas à pas.
*   [`docs/mwi_tutorial_crawl.md`](docs/mwi_tutorial_crawl.md) — tutoriel de constitution d'un corpus sur une étude de cas francophone.

---

# Installation

**Trois options d'installation :** Docker Compose (recommandé), Docker manuel ou Python en local.  
Sauf mention contraire, lancez chaque commande depuis la racine du dépôt. Sous Windows, utilisez un terminal compatible Bash (Git Bash ou WSL) pour les scripts shell ; pour les commandes Python, utilisez `python` ou `py -3`.

> 📘 **Guide détaillé :** voir [docs/mwi_tutorial_install.md](docs/mwi_tutorial_install.md) pour des instructions d'installation complètes, avec des scripts de configuration interactifs.

## Démarrage rapide : Docker Compose (recommandé)

**Installation automatisée en une seule commande :**
```bash
./scripts/docker-compose-setup.sh [basic|api|llm]
```
Si vous omettez l'argument, le script utilise `basic`. Choisissez `api` pour configurer SerpAPI/SEO Rank/OpenRouter, ou `llm` pour préparer en plus les dépendances embeddings/NLI.

Sous Windows, lancez le script depuis un shell compatible Bash :
- Git Bash : `./scripts/docker-compose-setup.sh`
- PowerShell : `& "C:\Program Files\Git\bin\bash.exe" ./scripts/docker-compose-setup.sh`
- WSL : `wsl bash ./scripts/docker-compose-setup.sh`
Un double-clic sur le fichier `.sh` ne l'exécute pas.

**Ou pas à pas (terminal de la machine hôte) :**

1. Cloner le projet :
   ```bash
   git clone https://github.com/MyWebIntelligence/mwi.git
   cd mwi
   ```
2. Générer `.env` pour Docker Compose (assistant interactif) :
   ```bash
   python scripts/install-docker-compose.py
   ```
   Sous Windows, vous pouvez aussi utiliser `py -3 scripts/install-docker-compose.py`.
3. Construire et démarrer le conteneur :
   ```bash
   docker compose up -d --build
   ```
   L'image fabrique son propre `settings.py` à partir de `settings-example.py`
   au build : ses valeurs viennent de `.env`, que `docker-compose.yml` relaie
   au conteneur. Rien n'est créé dans le conteneur.
4. Initialiser puis vérifier la base de données :
   ```bash
   docker compose exec mwi python mywi.py db setup
   docker compose exec mwi python mywi.py land list
   ```
   `db setup` supprime toutes les tables : sur un dossier de données qui porte
   déjà une base, lancez plutôt `db migrate` (le script d'installation fait ce
   choix lui-même).

> ⚠️ L'image ne porte aucun `settings.py` de l'hôte : le contexte de build n'admet que le code (`.dockerignore`), et un réglage sans variable d'environnement (les heuristiques, `parallel_connections`) garde la valeur du gabarit. Pour garder un `settings.py` personnel, montez-le en lecture seule sur `/app/settings.py` (exemple commenté dans `docker-compose.yml`) ; aucun assistant ne se lance dans le conteneur.  
> Le conteneur tourne sous le compte `mwi`, uid `10001` (argument de build `MYWI_UID`, posé dans `.env`) : sur un hôte Linux, le dossier de données doit être inscriptible par cet uid, ou construisez avec `MYWI_UID=$(id -u)`. Un dossier créé par root se donne depuis l'hôte, `sudo chown -R 10001 data` : le conteneur n'a aucun privilège pour le faire, même en root.

**Où sont mes données ?**

- Ordinateur : `./data` (par défaut) ou le chemin défini dans `.env`
- Conteneur : `/app/data` (correspondance automatique)

**Gestion :**
```bash
docker compose up -d       # Démarrer
docker compose down        # Arrêter
docker compose logs mwi    # Voir les logs
docker compose exec mwi bash  # Entrer dans le conteneur
```

---

## Docker manuel (avancé)

Pour des tests rapides, ou quand Compose n'est pas disponible :
```bash
# Construction (ou : make image, puis make image-check)
docker build -t mwi:latest .

# Exécution (les réglages viennent de l'environnement : ajoutez --env-file .env si vous en gardez un)
docker run -dit --name mwi -v ~/mywi_data:/app/data mwi:latest

# Initialisation (dossier de données neuf ; sur une base existante, lancez db migrate)
docker exec -it mwi python mywi.py db setup

# Utilisation
docker exec -it mwi python mywi.py land list
```

> ⚠️ L'image fabrique son `settings.py` à partir de `settings-example.py` : passez les réglages en variables d'environnement (`-e NOM=valeur`, `--env-file .env`), ou montez un fichier personnel en lecture seule (`-v "$PWD/settings.py:/app/settings.py:ro"`). Le conteneur tourne sous l'uid `10001` : sur un hôte Linux, `~/mywi_data` doit être inscriptible par cet uid.

**Construire et contrôler avec `make`.** `make image` construit `MWI_IMAGE` (par défaut `mwi:latest`) avec les arguments de build `WITH_ML`, `WITH_PLAYWRIGHT_BROWSERS` et `MYWI_UID` (par défaut `0`, `0`, `10001`), chacun réglable en ligne de commande : `make image WITH_PLAYWRIGHT_BROWSERS=1 MWI_IMAGE=mwi:playwright`. `make image-check` (même `MWI_IMAGE`) joue sept contrôles sur l'image construite et s'arrête au premier échec : l'uid, le contenu de `/app`, `settings.py` identique au gabarit, `import settings`, `python mywi.py search check` sans réseau ni avertissement de repli NLTK, la version de SQLite, et une page extraite par `mercury-parser` ; sa dernière ligne est `image-check: OK`. Les deux demandent Docker.

**Les mêmes sources à chaque construction.** Les images de base et `uv` sont nommés par empreinte, les paquets Python viennent de `uv.lock`, Mercury Parser de `scripts/mercury/package-lock.json` (aucun script de paquet ne tourne), les tokenizers NLTK et SQLite sont contrôlés contre leur empreinte. Les paquets Debian sont ceux du jour dans la distribution. Les correctifs de sécurité des images de base arrivent avec une nouvelle empreinte : l'en-tête du `Dockerfile` dit comment la changer. `docker-compose.yml` lance les conteneurs sans aucune capacité Linux (`cap_drop: ALL`, `no-new-privileges`) et garde au plus 30 Mo de journaux ; avec `docker run`, ajoutez `--cap-drop ALL --security-opt no-new-privileges`.

**Gestion :** `docker stop mwi` · `docker start mwi` · `docker rm mwi`

---

## Installation locale

**Pré-requis :** [uv](https://docs.astral.sh/uv/) et git. uv provisionne
l'interpréteur Python (3.10+) et l'environnement virtuel pour vous — aucune
installation séparée de `python`/`pip`/`venv` n'est nécessaire.

Installer uv une seule fois :
```bash
curl -LsSf https://astral.sh/uv/install.sh | sh        # macOS / Linux
# Windows (PowerShell) : powershell -c "irm https://astral.sh/uv/install.ps1 | iex"
# ou : brew install uv   /   pipx install uv
```

**Mise en place rapide :**
```bash
# 1. Cloner
git clone https://github.com/MyWebIntelligence/mwi.git
cd mwi

# 2. Créer l'environnement depuis le lockfile (base + outils de dev).
#    uv lit .python-version (3.11) et télécharge cet interpréteur s'il est absent.
uv sync

# 3. Configurer (assistant interactif)
uv run python scripts/install-basic.py

# 4. Initialiser la base de données
uv run python mywi.py db setup

# 5. Vérifier
uv run python mywi.py land list
```

`db setup` supprime toutes les tables de la base avant de construire le
schéma. Son invite donne le chemin absolu du fichier et ce qui serait perdu
(nombre de lands, d'expressions et d'extraits tagués ; `0` pour un fichier
neuf) ; toute autre réponse que `Y` imprime `Aborted` et sort en code `1`. Les
suppressions et le nouveau schéma forment une seule transaction : interrompue,
la commande laisse la base telle qu'elle était.

`uv run <cmd>` s'exécute dans le venv du projet et le re-synchronise à la volée —
pas besoin de `source .venv/bin/activate` (vous pouvez toujours activer `.venv`
manuellement si vous préférez). Vous modifiez les dépendances ? Changez
`pyproject.toml`, puis lancez `make lock` pour rafraîchir `uv.lock` et les deux
fichiers générés, `requirements.txt` et `requirements-ml.txt`. `make audit`
compare le verrou aux avis de sécurité publiés. Préférez Python 3.11.5 ou plus
récent : soupsieve publie ses correctifs à partir de cette version, et Pillow et
filelock n'en publient plus pour 3.10.

**Repli pip (sans uv).** Deux fichiers sont générés depuis le verrou, avec la
version et les empreintes de chaque paquet (pip refuse une archive différente) :
`requirements.txt`, et `requirements-ml.txt`, le même plus les extras ML. Le flux
classique continue de fonctionner :
```bash
python3 -m venv .venv && source .venv/bin/activate   # Windows : .\.venv\Scripts\activate
python -m pip install -U pip
python -m pip install -r requirements.txt            # ou requirements-ml.txt : base + ML
python scripts/install-basic.py
python mywi.py db setup
```

**Étapes optionnelles :**

- **Configuration des API :** `uv run python scripts/install-api.py`
- **LLM/embeddings (extras ML) :** `uv sync --extra ml && uv run python scripts/install-llm.py`
- **Navigateur headless (Playwright), dernier recours de la récupération :**
  - Navigateurs : `uv run python install_playwright.py`
  - Bibliothèques Debian/Ubuntu : `sudo apt-get install libnspr4 libnss3 libdbus-1-3 libatk1.0-0 libatk-bridge2.0-0 libatspi2.0-0 libxcomposite1 libxdamage1 libxfixes3 libxrandr2 libgbm1 libxkbcommon0 libasound2`
  - Docker : posez `MYWI_WITH_PLAYWRIGHT_BROWSERS=1` dans `.env` et reconstruisez (`docker compose up -d --build`) : Chromium et ses bibliothèques système viennent avec le build, et rien ne s'installe dans le conteneur
  - Sert à la seule cascade de fetch (`crawl_fallback_playwright=True` dans
    `settings.py`) : une seule instance Chromium est lancée par crawl, quel que
    soit le nombre de pages qui en ont besoin.

**Dépendance de la cascade de fetch (sprint-403) :** `requirements.txt` inclut
désormais `curl_cffi>=0.15.0`. Elle permet l'imitation TLS (Chrome 120), afin que
les pages qui renvoient `403`/`429` à un simple `aiohttp` à cause de l'empreinte
Cloudflare puissent tout de même être récupérées sans lancer un navigateur complet.
Activée par défaut ; peut être désactivée avec `crawl_fallback_curl_cffi = False`
dans `settings.py`.

**Dépannage NLTK (Windows/macOS) :**
```bash
uv run python -m nltk.downloader punkt punkt_tab
# En cas d'erreur SSL : uv pip install certifi
```

---

## Scripts utiles

**Démarrages rapides**
- `scripts/docker-compose-setup.sh` — amorçage Docker de bout en bout (crée `.env` ou le sauvegarde, lance l'assistant, construit l'image, démarre le conteneur, initialise la base et peut lancer un test sommaire (smoke test) des API/du ML). Lancez `./scripts/docker-compose-setup.sh [basic|api|llm]`.

**Assistants de configuration interactifs**
- `scripts/install-docker-compose.py` — écrit `.env` pour Compose (fuseau horaire, chemin des données sur l'hôte ↔ `/app/data`, options de build Playwright/ML, clés SerpAPI/SEO Rank/OpenRouter, valeurs par défaut des embeddings/NLI). Lancez `python scripts/install-docker-compose.py [--level basic|api|llm] [--output .env]`.
- `scripts/install-basic.py` — génère un `settings.py` minimal (chemin de stockage, timeouts réseau, concurrence, user agent, analyse des médias, heuristiques par défaut). Lancez `uv run python scripts/install-basic.py [--output settings.py]`.
- `scripts/install-api.py` — enregistre les identifiants SerpAPI, SEO Rank et OpenRouter dans `settings.py` (avec repli sur les variables d'environnement). Lancez `uv run python scripts/install-api.py [--output settings.py]`.
- `scripts/install-llm.py` — configure le fournisseur d'embeddings, les modèles/backends NLI et les paramètres de relance et de traitement par lots, après avoir vérifié les dépendances ML. Lancez `uv run python scripts/install-llm.py [--output settings.py]`.

**Diagnostics & récupération**
- `scripts/test-apis.py` — valide les clés d'API configurées ; accepte `--serpapi`, `--seorank`, `--openrouter` ou `--all` (ajoutez `-v` pour une sortie détaillée). Lancez `uv run python scripts/test-apis.py ...`.
- `scripts/sqlite_recover.sh` — outil de réparation SQLite non destructif (voir [Récupération SQLite](#récupération-sqlite)). Lancez `scripts/sqlite_recover.sh [INPUT_DB] [OUTPUT_DB]`.

**Utilitaires**
- `scripts/install-nltk.py` — télécharge les tokenizers `punkt` et `punkt_tab` requis par NLTK. Lancez `uv run python scripts/install-nltk.py`.
- `scripts/crawl_robuste.sh` — boucle de relance autour de `land crawl`, par tours de 100 pages. Exécutez-le avec `bash scripts/crawl_robuste.sh LAND_NAME [ROUNDS]` (le nom du land est obligatoire, `ROUNDS` vaut 230 par défaut) ; un tour est relancé quand `land crawl` sort avec un code non nul.
- `scripts/install_utils.py` — bibliothèque d'utilitaires partagée par les assistants d'installation interactifs (non exécutable seule).

---

# Utilisation

## Notes générales

**Codes de sortie.** Le code dit comment le travail s'est passé, et non
seulement que la commande est allée à son terme.

| Code | Sens |
|------|------|
| 0 | Le travail est fait, ou il n'y avait rien à faire (`land list` sur une base sans land, un `land crawl` sans page restant à récupérer). |
| 1 | Un land introuvable (`land list --name=<absent>` compris), un nom de land déjà pris (`Land "<nom>" already exists`), une valeur refusée (un type d'export inconnu, un nom qu'un nouveau land ne peut prendre), une confirmation refusée ou une entrée standard fermée (`Aborted (no input)`), un export sans enregistrement (`No records to export` ; le fichier est écrit quand même), une exécution dont toutes les unités tentées ont échoué, une écriture perdue sur une base verrouillée, un fichier `--db` introuvable ou d'un autre programme, un fichier `--path` illisible, une erreur sur le fichier de la base (verrouillé, en lecture seule, plein, abîmé : une ligne sur stderr, `Database error: <raison>`), toute autre exception non rattrapée, avec sa trace. |
| 2 | Une erreur d'usage, signalée par argparse (une option inconnue, une valeur manquante) ou par le moteur (un objet ou un verbe inconnu, un sous-verbe manquant, un argument requis absent) : une ligne sur stderr, comme `Invalid object nope`, sans trace Python. |

Un échec partiel sort en `0` avec son compte : quand des unités échouent
et qu'au moins une réussit, la ligne de résumé compte les erreurs
(`N expressions processed (M errors)`). Six commandes échouent quand toutes
les unités tentées ont échoué : `land crawl`, `land readable`,
`land consolidate` et `db fix_archive_domains` (des expressions tentées,
aucune traitée ou mise à jour), `land normalize` (des changements sautés
sur une erreur, aucun renommage ni fusion) et `land addurl` (des URL
données, aucune ajoutée, toutes refusées comme non crawlables). Jusqu'en
2026-09, toute exécution sortait en `0`, si bien qu'un enchaînement comme
`mywi.py land crawl ... && mywi.py land export ...` continuait après une
étape qui avait échoué. Si un de vos scripts comptait là-dessus, il
s'arrêtera désormais là où il aurait toujours dû s'arrêter.

**Sortie standard.** Chaque ligne est écrite dès qu'elle est imprimée,
dans un tube comme dans un terminal : un programme qui lit la sortie de
`mywi.py` ligne à ligne reçoit chaque ligne de progression au moment où
elle se produit, et garde les lignes imprimées avant qu'une commande soit
tuée. Un land qui n'existe pas est signalé sur une seule ligne, la même
pour toutes les commandes : `Land "<nom>" not found`.

*   **Version.** `uv run python mywi.py --version` affiche
    `mywebintelligence <version>` et sort en `0`. La commande ne demande ni
    `settings.py` ni dossier de données, et `--help` ne la liste pas. Où que
    `--version` figure comme argument entier, le reste de la ligne est ignoré
    et rien d'autre n'est exécuté.
*   **Toutes les commandes ci-dessous sont écrites pour l'installation locale avec uv**
    (celle qui est recommandée) : `uv run python mywi.py ...`, lancée depuis la racine
    du dépôt. `uv run` s'exécute dans le `.venv` du projet — rien à activer, et
    l'environnement est resynchronisé à la volée.
*   **Dans le conteneur Docker, retirez le préfixe `uv run `** et tapez
    `python mywi.py ...` : l'image place déjà son environnement dans le `PATH`.
    Il en va de même pour un venv activé à la main (repli pip).
*   Si vous utilisez Docker, exécutez d'abord `docker exec -it mwi bash` pour entrer dans le conteneur. Le shell tourne sous le compte `mwi`, non sous root : l'invite ressemble à `mwi@<container_id>:/app$`.

```bash
# Vérifier que le service tourne
docker compose up -d
# Entrer dans le conteneur
docker compose exec mwi bash
# ou
docker exec -it mwi bash
#  >>> L'invite ressemble généralement à mwi@<container_id>:/app$

# Puis lancer n'importe quelle commande de l'application — sans `uv run`
python mywi.py land list
```

*   Les arguments comme `LAND_NAME` ou `TERMS` sont des marqueurs génériques ; remplacez-les par vos valeurs réelles.
*   Le notebook tutoriel (`docs/mwi_tutorial.ipynb`) requiert en plus `jupyter` et `pandas` — volontairement **absents** des dépendances du projet (réservés au notebook). Laissez uv les fournir pour la seule durée de la session : `uv run --with jupyter --with pandas jupyter lab docs/mwi_tutorial.ipynb`.

Si vous préférez un venv activé au préfixe `uv run` :

```bash
# macOS / Linux
source .venv/bin/activate

# Windows PowerShell
.\.venv\Scripts\Activate.ps1

# Invite de commandes Windows (cmd.exe)
.\.venv\Scripts\activate.bat

# Puis lancer n'importe quelle commande de l'application, sans `uv run`
python mywi.py land list
```

## Gestion des lands

Un « Land » est un concept central de MyWI : il représente un domaine ou un sujet de recherche précis.

---

### 1. Créer un nouveau land

Créer un nouveau land (sujet/projet de recherche).

```bash
uv run python mywi.py land create --name="MyResearchTopic" --desc="A description of this research topic"
```

| Option      | Type   | Requis | Défaut  | Description                                 |
|-------------|--------|--------|---------|---------------------------------------------|
| --name      | str    | Oui    |         | Nom du land (identifiant unique)            |
| --desc      | str    | Non    |         | Description du land                         |
| --lang      | str    | Non    | fr      | Code de langue du land (défaut : fr)        |
| --fullhtml  | str    | Non    | FALSE   | Si `TRUE`, les crawls de ce land stockent par défaut le HTML brut dans `expression.html` |

Un nom déjà pris est refusé : la commande affiche
`Land "<nom>" already exists`, n'écrit rien et sort en `1`.

Le nom entre dans celui des fichiers exportés. Un nouveau land ne peut prendre
un nom vide, de plus de 120 caractères, qui commence par un point, ou qui
contient `/`, `\` ou un caractère de contrôle : la commande affiche
`Land name refused: <raison>` et sort en `1`. Un land créé avant cette règle
garde son nom, et toutes les commandes le prennent encore.

**Exemple :**
```bash
uv run python mywi.py land create --name="AsthmaResearch" --desc="Research on asthma and air quality" --lang="en"

# Land qui stocke par défaut le HTML complet de chaque page crawlée
uv run python mywi.py land create --name="AsthmaArchive" --desc="HTML archive" --fullhtml=TRUE
```

---

### 2. Lister les lands créés

Lister tous les lands ou afficher les propriétés d'un land précis.

- Lister tous les lands :
  ```bash
  uv run python mywi.py land list
  ```
- Afficher le détail d'un land précis :
  ```bash
  uv run python mywi.py land list --name="MyResearchTopic"
  ```

| Option   | Type | Requis | Défaut | Description                          |
|----------|------|--------|--------|--------------------------------------|
| --name   | str  | Non    |        | Nom du land dont afficher le détail  |

Sur une base sans land, `land list` affiche `No land created` et sort en
`0` : rien à lister n'est pas un échec. Avec `--name` d'un land qui n'existe
pas, la commande affiche la même ligne et sort en `1`.

La vue détaillée affiche, pour chaque land :
- Le nombre de termes du dictionnaire.
- Le nombre total d'expressions (et combien restent à crawler).
- La répartition des statuts HTTP.
- La **répartition des méthodes de récupération** (sprint-403) : la stratégie qui
  a fourni le HTML de chaque page crawlée — `aiohttp`, `curl_cffi`, `playwright`,
  `archive_org`, ou `unknown` pour les pages crawlées avant la migration.
- Le **stockage du HTML complet** (sprint-html) : la politique `ON|OFF`, ainsi que
  le nombre et la taille cumulée des expressions dont le HTML brut est archivé dans
  `expression.html`. Affiché seulement quand la politique est active ou que des
  données anciennes existent. Exemple :
  `Full HTML: policy=ON — 156544 expressions stored (3812.7 MB)`.
- Le résumé du pipeline d'embeddings (paragraphes / embeddings / pseudolinks).

---

### 3. Ajouter des termes à un land

Ajouter des mots-clés ou des locutions à un land.

```bash
uv run python mywi.py land addterm --land="MyResearchTopic" --terms="keyword1, keyword2, related phrase"
```

| Option   | Type | Requis | Défaut | Description                                        |
|----------|------|--------|--------|----------------------------------------------------|
| --land   | str  | Oui    |        | Nom du land auquel ajouter les termes              |
| --terms  | str  | Oui    |        | Liste de termes/mots-clés séparés par des virgules |

Chaque morceau perd ses espaces de bord et un morceau vide est écarté :
`"climat, "` n'ajoute que `climat`. Un terme de plusieurs mots reste entier.
Sans aucun terme (`--terms=" , "`), la commande imprime
`No term given — nothing to do`, sort en `0` et ne recalcule rien.

---

### 4. Ajouter des URLs à un land

Ajouter des URLs à un land, directement ou depuis un fichier.

- Directement :
  ```bash
  uv run python mywi.py land addurl --land="MyResearchTopic" --urls="https://example.com/page1, https://anothersite.org/article"
  ```
- Depuis un fichier (une URL par ligne) :
  ```bash
  uv run python mywi.py land addurl --land="MyResearchTopic" --path="/path/to/your/url_list.txt"
  ```
  *(Si vous utilisez Docker, assurez-vous que ce fichier est accessible depuis le conteneur, par exemple dans votre volume de données monté.)*

| Option   | Type | Requis | Défaut | Description                                          |
|----------|------|--------|--------|------------------------------------------------------|
| --land   | str  | Oui    |        | Nom du land auquel ajouter les URLs                  |
| --urls   | str  | Non    |        | Liste d'URLs à ajouter, séparées par des virgules    |
| --path   | str  | Non    |        | Chemin d'un fichier contenant les URLs (une par ligne) |

`--urls` découpe sur la virgule : une URL qui contient une virgule est
coupée en deux. Donnez-la dans un fichier avec `--path`, une URL par ligne,
où elle reste entière. Chaque URL donnée non vide reçoit une ligne, puis
viennent deux lignes de bilan :

```text
Added URL: https://example.com/page1 to land MyResearchTopic
Already in land: https://anothersite.org/article
Refused URL: https://example.com/report.pdf (not crawlable)
Refused URL: https://example.com/old (removed from this land)
Refused line 7: not an http(s) address
1 URLs created in land MyResearchTopic
1 URLs already in land MyResearchTopic, 3 refused
```

`Added URL` n'est imprimé que pour une création. `Already in land` désigne
une adresse que le land contient déjà après normalisation, avant l'appel ou
donnée deux fois dans le même appel. Une URL refusée n'est pas crawlable
(hors http(s), extension binaire, adresse du réseau local) ou a été retirée de
ce land (corbeille ou registre d'exclusion). Une ligne du fichier qui n'est pas
une adresse http(s) est désignée par son numéro, son texte n'est pas imprimé.
Un fichier illisible (absent, dossier, texte qui n'est pas en UTF-8) n'ajoute
rien et sort en `1`, sur une ligne de stderr :
`--path: cannot read the file (<raison>)`.
La commande échoue (sortie `1`) quand des URL sont
données et que toutes sont refusées ; un passage dont toutes les URL sont
déjà dans le land réussit.

---

### 5. Récupérer des URLs via SerpAPI (Google)

Amorcer un land avec des URLs issues des résultats de recherche Google, via
SerpAPI. Seules les nouvelles URLs sont insérées ; les entrées existantes
conservent leurs données mais reçoivent un titre si l'API en a renvoyé un.

```bash
uv run python mywi.py land urlist --name="MyResearchTopic" --query="(gilets jaunes) OR (manifestation)" \
  --datestart=2023-01-01 --dateend=2023-03-31 --timestep=week
```

| Option      | Type  | Requis | Défaut  | Description |
|-------------|-------|--------|---------|-------------|
| --name      | str   | Oui    |         | Land qui reçoit les URLs |
| --query     | str   | Oui    |         | Requête de recherche (toute chaîne booléenne valide) |
| --engine    | str   | Non    | google  | Moteur SerpAPI : `google`, `bing` ou `duckduckgo`. Les filtres de date exigent `google` ou `duckduckgo`. |
| --datestart | str   | Non    |         | Début du filtre de date (`YYYY-MM-DD`) |
| --dateend   | str   | Non    |         | Fin du filtre de date (`YYYY-MM-DD`) |
| --timestep  | str   | Non    | week    | Taille de la fenêtre lors du parcours entre les deux dates (`day`, `week`, `month`) |
| --sleep     | float | Non    | 1.0     | Délai de base (en secondes) entre deux pages, pour respecter les limites de débit |
| --lang      | str   | Non    | fr      | Liste de langues séparées par des virgules ; la première valeur est utilisée pour SerpAPI |
| --progress  | flag  | Non    | off     | Affiche une ligne de progression par fenêtre de dates (activé automatiquement quand une plage de dates est fixée) |

> **Clé d'API** — renseignez `settings.serpapi_api_key` ou exportez
> `MWI_SERPAPI_API_KEY` avant de lancer la commande.

Une commande entre dans l'historique comme une seule requête, quel que soit
le nombre de fenêtres de dates qui la découpent : une ligne `searchquery`
(`strategy = urlist`, `providers_requested = serpapi:<moteur>`, `date_from`
et `date_to` à minuit du premier et du dernier jour de la période, `NULL`
sans dates, `num_requested = 0`, `num_collected` = URL distinctes stockées,
`usage_report` avec les pages servies par SerpAPI, les erreurs, le dernier
statut d'erreur et, pour une période, `windows` : le pas, les fenêtres
demandées, faites et en échec), puis une ligne `searchresultlog` par URL
stockée (meilleur rang rendu par SerpAPI, sinon ordre d'arrivée ;
fournisseurs `serpapi:<moteur>`) et une ligne `expressionquery`
(profondeur 0). La ligne est écrite avec la première fenêtre et complétée par
chacune des suivantes : une interruption ne coûte que la fenêtre en cours.
`completed_at` reste vide quand une fenêtre a été abandonnée ou la commande
arrêtée. La commande affiche `[urlist] query id=<n>` une seule fois. Une URL
que le land contient déjà sous sa forme normalisée compte comme sautée, pas
comme nouvelle. Aucun terme n'entre au dictionnaire. Les
codes de sortie ne changent pas.

> **Voir aussi** : le nouveau **Routeur de recherche multi-API** (section suivante)
> est la voie recommandée pour amorcer les Lands en MWI v2. `land urlist` est
> conservé pour la compatibilité et pour les collectes Google ponctuelles filtrées
> par date.

---

### 6. Routeur de recherche multi-API

Collecter des URLs de départ auprès de **cinq fournisseurs** au plus, en une seule
commande — SearXNG (auto-hébergé), Brave, Serper, SerpAPI, Tavily — avec deux
stratégies d'orchestration (`fallback` pour préserver les quotas, `parallel` pour
la triangulation). Chaque collecte est journalisée dans les tables `searchquery`
et `searchresultlog` pour la reproductibilité (JOSS).

#### Démarrage rapide (SearXNG seul — aucune clé d'API requise)

```bash
# 1. Donner sa clé à l'instance SearXNG locale, une fois (docker/searxng/.env
#    est ignoré par git ; le compose refuse de démarrer sans SEARXNG_SECRET),
#    puis la démarrer. Elle n'écoute que sur 127.0.0.1:8888.
grep -qs "^SEARXNG_SECRET=" docker/searxng/.env || (umask 077; printf "SEARXNG_SECRET=%s\n" "$(openssl rand -hex 32)" >> docker/searxng/.env)
cd docker/searxng && docker compose up -d
cd ../..

# 2. Vérifier les fournisseurs configurés.
uv run python mywi.py search check
# searxng yes / brave no / serper no / serpapi no / tavily no

# 3. Exécuter une recherche et amorcer un Land.
uv run python mywi.py land create --name=DemoSearch --desc="search router demo"
uv run python mywi.py search run --land=DemoSearch \
                          --query="humanités numériques" \
                          --limit=20 --strategy=fallback
```

#### Commandes

| Commande | Description |
|---------|-------------|
| `uv run python mywi.py search check` | Tableau configuré / non configuré par fournisseur, et un avertissement quand `SEARXNG_BASE_URL` envoie les requêtes en `http` à une adresse publique |
| `uv run python mywi.py search run --land=X --query=… [--limit=20] [--strategy=fallback\|parallel] [--language=fr] [--providers=searxng,brave]` | Exécute la recherche, dédoublonne les URLs **après normalisation d'URL** (les variantes d'une même page — trackers, ordre des paramètres, Wayback — sont fusionnées en un seul résultat : fournisseurs concaténés, meilleur rang conservé, titre et extrait complétés s'ils manquaient), insère les Expressions dans le Land. **`--limit` plafonne les résultats PAR FOURNISSEUR**, et non au total : avec `--strategy=parallel` et deux fournisseurs, vous pouvez obtenir jusqu'à `limit x providers` URLs distinctes (la liste fusionnée n'est jamais tronquée — la tronquer jetterait la triangulation pour laquelle `parallel` existe). Avec `fallback`, vous en obtenez au plus `limit`, fournies par le premier fournisseur qui répond. `SearchQuery.num_requested` stocke donc un chiffre par fournisseur. |
| `uv run python mywi.py search list --land=X` | Liste les lignes `SearchQuery` passées d'un Land |
| `uv run python mywi.py search delete --land=X --query-id=N` | Supprime une requête de l'historique ; ses pages restent, et le journal garde la requête d'où vient chacune |
| `uv run python mywi.py search usage --land=X` | Rapport d'usage agrégé par fournisseur (appels, erreurs, statut, quota) |

Chaque `search run` écrit une ligne `searchquery` : les fournisseurs demandés
dans `providers_requested` (en minuscules, joints par `+` ; tous les
fournisseurs configurés quand `--providers` est omis), `created_at` au
lancement, avant la réponse des fournisseurs, et une ligne `expressionquery`
(profondeur 0) par résultat stocké, dans la transaction de sa ligne
`searchresultlog`. En plus de ses lignes existantes, la commande affiche
`[search run] query id=<n>` après l'écriture et
`[search run] <K> refused (removed from this land or not crawlable).` après
la ligne de bilan, K comptant les résultats que le moteur a refusés. Une
recherche vide et une recherche où chaque fournisseur a échoué sortent toutes
deux en `0` et écrivent chacune leur ligne ; `usage_report` les distingue.
Aucun terme n'entre au dictionnaire.

#### Configuration

Ajoutez à `settings.py` les clés dont vous disposez. Le fichier dot-env n'est lu que par **Docker Compose** — il n'y a pas de chargeur dotenv dans `mwi/`, donc une clé placée là est invisible pour une exécution locale `uv run python mywi.py` :

```bash
SEARXNG_BASE_URL=http://localhost:8888  # défaut
BRAVE_API_KEY=...                       # optionnel
SERPER_API_KEY=...                      # optionnel
SERPAPI_API_KEY=...                     # optionnel (repli sur l'ancien serpapi_api_key)
TAVILY_API_KEY=...                      # optionnel
SEARCH_DEFAULT_STRATEGY=fallback        # ou "parallel"
SEARCH_PROVIDER_TIMEOUT=30              # secondes
```

Une clé manquante désactive silencieusement le fournisseur correspondant — le
routeur ne lève jamais d'erreur sur un fournisseur non configuré.

> 📘 **Documentation complète** :
> - Guide utilisateur : [`docs/search_router.md`](docs/search_router.md) (commandes, cadre légal, reproductibilité JOSS).
> - Guide développeur : [`docs/search_router_architecture.md`](docs/search_router_architecture.md) (diagramme de séquence, recette pour ajouter un nouveau fournisseur).
> - Mise en place de SearXNG : [`docs/searxng_setup.md`](docs/searxng_setup.md).

---

### 7. Supprimer un land ou des expressions

Supprimer un land entier, ou seulement les expressions situées sous un seuil de pertinence.

- Supprimer un land entier :
  ```bash
  uv run python mywi.py land delete --name="MyResearchTopic"
  ```
- Supprimer les expressions dont la pertinence est inférieure à une valeur donnée :
  ```bash
  uv run python mywi.py land delete --name="MyResearchTopic" --maxrel=MAXIMUM_RELEVANCE
  # p. ex., --maxrel=1 supprime les pages de pertinence 0
  ```
  `--maxrel` est un **entier** et la comparaison est **stricte**
  (`relevance < maxrel`) : la plus petite valeur utile est donc `1`. Une valeur
  inférieure à 1 est **refusée** : la pertinence est soit NULL, soit un entier
  positif ou nul, donc `relevance < 0` ne correspondrait à rien, et un `--maxrel`
  nu (qu'argparse lit comme `0`) était autrefois pris pour « aucun seuil » et
  supprimait le land entier. Omettez complètement l'option si c'est ce que vous
  voulez.

  Avant de supprimer, la commande annonce exactement ce qu'elle s'apprête à
  retirer et attend un `Y` :

  ```text
  the ENTIRE land "MyResearchTopic" and all its data (1843 expression(s)) will be deleted, type 'Y' to proceed :
  12 crawled expression(s) with relevance < 1 in land "MyResearchTopic", 3 protected page(s) kept will be deleted, type 'Y' to proceed :
  ```

  Avec `--maxrel`, les pages protégées sont conservées et comptées : une
  page codée (elle porte un extrait tagué), corrigée, marquée à revoir ou
  attribuée n'est jamais supprimée par le seuil (depuis la migration 018 ;
  elle partait auparavant avec ses extraits). La suppression du land entier
  n'épargne rien ; son annonce ajoute `of which N protected, N tagged
  content(s), N assigned page(s), N page(s) in the trash` quand l'un de ces
  comptes n'est pas nul. `--prune-orphans` épargne un orphelin protégé.
  `--dry-run` imprime la même annonce. Toute autre réponse que `Y` imprime `Aborted`, ne supprime rien et
  sort en code `1`. `--force` supprime sans poser la question et ne lit rien
  sur stdin : sous `--force`, l'annonce est imprimée, sans la question,
  suivie de `(--force)`. Lancez d'abord la même commande avec `--dry-run`
  pour la voir avant toute suppression. `--dry-run` prévisualise toujours
  sous `--force`, et le refus sur une base sans cascades tient toujours.
- Supprimer les pages peu pertinentes **et** les liens non crawlés qu'elles ont laissés orphelins :
  ```bash
  # Prévisualiser d'abord (compte les orphelins, ne supprime rien)
  uv run python mywi.py land delete --name="MyResearchTopic" --maxrel=1 --prune-orphans --dry-run
  # Puis appliquer
  uv run python mywi.py land delete --name="MyResearchTopic" --maxrel=1 --prune-orphans
  ```
  Supprimer les pages de pertinence 0 retire leurs liens sortants ; les URLs non
  crawlées qu'elles avaient découvertes peuvent alors se retrouver sans aucun lien
  entrant. `--prune-orphans` supprime ces expressions inatteignables et toujours non
  crawlées (`depth > 0`, jamais récupérées, aucun lien entrant). Les URLs de départ
  (`depth 0`), les pages crawlées et les liens encore atteignables depuis une page
  conservée sont toujours gardés.

| Option         | Type | Requis | Défaut | Description                                         |
|----------------|------|--------|--------|-----------------------------------------------------|
| --name         | str  | Oui    |        | Nom du land à supprimer                             |
| --maxrel       | int  | Non    |        | Ne supprime que les expressions crawlées dont `relevance < maxrel`. Doit être **>= 1** ; une valeur inférieure ou nue est refusée. Les pages protégées (codées, corrigées, à revoir, attribuées) sont conservées. Omettez-la pour supprimer le land entier. |
| --prune-orphans| flag | Non    | False  | Après la suppression par --maxrel, supprime aussi les expressions non crawlées restées sans lien entrant (depth>0, fetched_at IS NULL). Sans --maxrel, n'élague que les URLs non crawlées actuellement orphelines (ne supprime jamais le land entier). |
| --dry-run      | flag | Non    | False  | Aperçu seulement : indique combien d'expressions/orphelins seraient supprimés, sans rien supprimer |
| --force        | flag | Non    | False  | Supprime sans la confirmation `Y` (stdin n'est pas lu). `--dry-run` prévisualise toujours |
| --vacuum       | flag | Non    |        | Lance VACUUM après la suppression pour récupérer l'espace disque (lent sur les grosses bases) |


## Lands multilingues

Le calcul de la pertinence tient compte de la langue : la tokenisation et le
stemming utilisent la ou les langues déclarées sur le land (`--lang`), et pas
seulement le français.

```bash
# Land monolingue anglais
uv run python mywi.py land create --name="EnglishTopic" --desc="..." --lang=en

# Land multilingue : un lemme par langue pour chaque terme (correspondance par union)
uv run python mywi.py land create --name="BilingualTopic" --desc="..." --lang=fr,en
uv run python mywi.py land addterm --land="BilingualTopic" --terms="work, policy"
```

Points clés :

- **Langues de stemming prises en charge** (Snowball, ISO 639-1) : `ar`, `da`, `de`,
  `en`, `es`, `fi`, `fr`, `hu`, `it`, `nl`, `no`, `pt`, `ro`, `ru`, `sv`.
  Une langue non prise en charge se replie sur l'identité en minuscules (pas de stemming).
- La **tokenisation** utilise le modèle punkt NLTK propre à chaque langue quand il
  existe ; `ar`, `hu` et `ro` n'ont pas de modèle punkt et utilisent un tokenizer
  de repli compatible unicode (les écritures cyrillique, arabe et grecque sont
  entièrement prises en charge).
- Chaque page est tokenisée et stemmée dans **sa propre langue** quand elle
  appartient aux langues du land, sinon dans la langue primaire du land.
- Une page dont la langue détectée est hors des langues du land obtient `0`,
  au crawl et dans chaque recalcul (`land readable`, `land consolidate`,
  `land addterm`, `land relemm`). Une page sans langue détectée n'est pas
  rejetée.
- `search run` et `land urlist` héritent de la langue primaire du land quand
  `--language` / `--lang` n'est pas fourni.
- Les **lands non francophones existants**, créés avant cette fonctionnalité, ont
  été lemmatisés avec le stemmer français. Corrigez-les avec :

  ```bash
  uv run python mywi.py db migrate                      # ajoute word.lang (migration 011)
  uv run python mywi.py land relemm --name="EnglishTopic"  # re-stemme les termes + recalcule la pertinence
  ```

## Collecte de données

### 1. Crawler les URLs du land

Crawler les URLs ajoutées à un land pour en récupérer le contenu.

```bash
uv run python mywi.py land crawl --name="MyResearchTopic" [--limit=NUMBER] [--http=HTTP_STATUS_CODE] [--retry-status=CSV]
```

| Option         | Type   | Requis | Défaut           | Description                                                                 |
|----------------|--------|--------|------------------|-----------------------------------------------------------------------------|
| --name         | str    | Oui    |                  | Nom du land dont les URLs sont à crawler                                    |
| --limit        | int    | Non    |                  | Nombre maximal d'URLs à crawler lors de cette exécution                     |
| --http         | str    | Non    |                  | Re-crawler uniquement les pages qui ont précédemment abouti à cette erreur HTTP (ex. 503) |
| --retry-status | str    | Non    |                  | Codes à relancer, séparés par des virgules, en ignorant `fetched_at` (ex. `403,429`) |
| --depth        | int    | Non    |                  | Ne crawler que les URLs restant à crawler à la profondeur indiquée ; avec `--query-id`, la profondeur depuis la requête, de `0` à `3` |
| --query-id     | int    | Non    |                  | Ne crawler que les pages de cette requête de recherche du land (voir ci-dessous) |
| --max-depth    | int    | Non    | dernière profondeur, sinon 1 | Avec `--query-id` : profondeur visée depuis la requête, de `0` (ses seuls résultats) à `3` ; pas avec `--depth` |
| --fullhtml     | str    | Non    | (défaut du land) | Surcharger la politique de stockage HTML du land (`TRUE`/`FALSE`) pour ce crawl |
| --issuecrawl   | str    | Non    | (réglage)        | `TRUE` (ou seul) : invite d'analyse de controverse pour cette exécution (voir ci-dessous) ; `FALSE` : l'invite standard, même si `openrouter_issue_mode` est activé ; absent : le réglage `openrouter_issue_mode` |
| --llm          | str    | Non    | (réglages)       | Gate OpenRouter de cette exécution : `false` ne l'appelle jamais ; absent ou `true`, elle est appelée quand les réglages l'activent (voir ci-dessous) |

**Exemples :**
```bash
uv run python mywi.py land crawl --name="AsthmaResearch"
uv run python mywi.py land crawl --name="AsthmaResearch" --limit=10
uv run python mywi.py land crawl --name="AsthmaResearch" --http=503
uv run python mywi.py land crawl --name="AsthmaResearch" --depth=2
uv run python mywi.py land crawl --name="AsthmaResearch" --depth=1 --limit=5
uv run python mywi.py land crawl --name="AsthmaResearch" --fullhtml=TRUE   # archiver le HTML brut
uv run python mywi.py land crawl --name="AsthmaResearch" --retry-status=403,429   # rattrapage par la cascade
uv run python mywi.py land crawl --name="AsthmaResearch" --issuecrawl     # gate en mode analyse de controverse
uv run python mywi.py land crawl --name="AsthmaResearch" --llm=false      # aucun appel LLM payant
uv run python mywi.py land crawl --name="AsthmaResearch" --query-id=12 --max-depth=2   # une requête de recherche
uv run python mywi.py land crawl --name="AsthmaResearch" --query-id=12 --depth=1       # sa seule profondeur 1
```

> **Crawler une requête de recherche (`--query-id`, `--max-depth`)** — les
> résultats de `search run` et de `land urlist` sont rattachés à leur requête
> (profondeur 0 dans `expressionquery`). `--query-id=N` ne lit que les pages
> de cette requête : ses résultats, puis les pages qu'ils citent, niveau par
> niveau jusqu'à `--max-depth`, en une seule exécution. Avec
> `--depth` à la place, il ne lit que les pages à cette profondeur depuis la
> requête, pour crawler les profondeurs l'une après l'autre ; les niveaux
> supérieurs y mènent sans être lus, la file imprimée est celle de cette
> profondeur, et les deux options sont refusées ensemble. Une page rejoint la requête par les liens enregistrés dans le
> land, quel que soit le crawl qui les a écrits : une page déjà lue par le
> corpus ou par une autre requête est rattachée sans être relue, et une page
> commune à deux requêtes compte dans les deux. Les liens d'une page sont
> suivis tant que sa profondeur depuis la requête est inférieure à
> `--max-depth` ; une page hors de la requête n'est jamais lue. Une page lue
> au dernier niveau d'un crawl n'enregistre aucun lien sortant (et une page
> relue à ce niveau garde ceux qu'elle avait) : quand un crawl plus profond
> l'atteint au-dessus de son dernier niveau, déjà lue et sans lien, ses liens
> sont reconstruits depuis son texte enregistré comme le fait
> `land consolidate`, sans nouvelle lecture, avant le niveau suivant (ligne
> `[crawl] query id=<n> depth <d>/<D>: <k> page(s) relinked from their stored
> text`) ; une page de pertinence 0 reste telle quelle, le crawl ne suivant
> aucun de ses liens. Sans
> `--max-depth`, la profondeur du dernier crawl de la requête s'applique,
> sinon 1. Une requête d'un autre land, `--max-depth` sans `--query-id` ou une
> profondeur hors de 0 à 3 sont refusés avant toute écriture (code de sortie
> 1). Le crawl imprime une ligne par niveau et la file restante à la fin, puis
> le bilan habituel (le marqueur de lot porte la profondeur depuis la requête) :
> ```
> [crawl] query id=12 depth 0/2: 20 page(s) to fetch
> [crawl] query id=12 depth 1/2: 143 page(s) to fetch
> [crawl] query id=12 depth 2/2: 610 page(s) to fetch
> [crawl] query id=12 queue: 0 page(s) left
> 770 expressions processed (3 errors)
> ```
> `searchquery.crawl_depth` prend la profondeur visée dès le lancement, et
> `crawled_at` est vidé ; `crawled_at` est posé (en UTC) à la fin seulement
> si aucune page de la requête ne reste à lire jusqu'à cette profondeur : une
> exécution coupée par `--limit` ou interrompue le laisse vide, et la suivante
> lit le reste. Une page lue pour une autre requête ne le pose jamais. Un
> crawl du land entier rattache ce qu'il trouve à chaque requête déjà
> crawlée, jusqu'à la profondeur de son dernier crawl ; une requête jamais
> crawlée garde ses seuls résultats.

> **Pages protégées et adresses retirées** — une page codée, corrigée,
> marquée à revoir ou attribuée garde son texte : le crawl ne la relit pas,
> `--http` et `--retry-status` compris. Une page marquée ou attribuée avant sa
> première collecte n'a pas encore de texte : elle est collectée et garde ses
> marques. Une page protégée pendant sa collecte garde son texte, ses liens et
> ses médias. Un lien vers une adresse retirée du land ou exclue est refusé ;
> le crawl les compte après son bilan :
> `[crawl] 2 link(s) to removed addresses`.

> **Gate LLM d'un crawl (`--llm`)** — le crawl appelle la gate OpenRouter sur
> chaque page récupérée dès que les réglages l'activent (`openrouter_enabled`,
> une clé et un modèle), un appel payant par page. `--llm=false` la coupe pour
> cette exécution, quels que soient les réglages (le crawl imprime
> `OpenRouter gate: off for this run (--llm=false)`) ; sans l'option, ou avec
> `--llm=true`, les réglages décident, comme avant. `land readable` et
> `land consolidate` lisent un `--llm` absent comme `false`.

> **Mode analyse de controverse (`--issuecrawl`)** — quand la gate OpenRouter
> est activée, `--issuecrawl` (ou `--issuecrawl=TRUE`) la force en *mode issue*
> pour cette exécution, en remplaçant la valeur par défaut du réglage
> `openrouter_issue_mode` ; `--issuecrawl=FALSE` force l'invite standard. Toute
> autre valeur est refusée (code de sortie 2). En mode
> issue, la gate ne conserve que les pages éditoriales / de prise de position
> qui engagent l'enjeu du projet (une position, un argument, une opinion, une
> analyse ou une information substantielle) et rejette les pages
> d'index/sommaire/navigation ainsi que les pages génériques de présentation
> d'entreprise. Voir
> [Gate de pertinence OpenRouter](#optionnel--gate-de-pertinence-openrouter-filtre-ia-ouinon)
> pour plus de détails.

> **Cascade anti-Cloudflare** — quand `aiohttp` renvoie un statut « rattrapable »
> (`403`, `406`, `429`, `503`, `520`, `521`, `523`, `526`, `ERR`), MWI bascule
> automatiquement sur `curl_cffi` (imitation de l'empreinte TLS, activé par
> défaut), puis, en option, sur Playwright (`crawl_fallback_playwright=True`
> pour l'activer, ~3-5 s/page), puis sur archive.org (activé par défaut ;
> `crawl_fallback_archive_org = False` garde chaque requête d'un crawl sur
> l'hôte de la page, et coupe aussi la recherche Wayback de `land readable`).
> La stratégie qui a
> finalement fourni le HTML est enregistrée dans `expression.fetch_method`
> (visible dans `uv run python mywi.py land list`).
> Utilisez `--retry-status=403,429` pour rejouer la cascade sur des URLs déjà
> crawlées sans réinitialiser leur `fetched_at`. Bloc de configuration :
> clés `crawl_fallback_*` dans `settings-example.py`.
>
> **Le crawl ne lit rien sur le réseau local.** Une page, un lien, un média ou
> une redirection qui mène à `127.0.0.1`, à `192.168.x.x` ou à un nom qui se
> résout vers une telle adresse n'est pas lu : la réponse d'un routeur ou d'un
> autre service n'entre jamais dans un corpus ; le statut de la page est `000`.
> Mettez `crawl_allow_local_addresses = True` dans `settings.py` pour crawler un
> intranet. L'hôte est jugé comme les clients le lisent
> (`http://%31%32%37.0.0.1/` est `127.0.0.1`), puis l'adresse que chaque
> connexion atteint, à chaque redirection. Quatre limites. `curl_cffi` et
> Chromium cherchent de nouveau l'adresse d'un nom après qu'il a été jugé : un nom
> qui en change entre-temps est demandé, sa réponse écartée. Chromium suit une
> redirection avant qu'on puisse la juger : là aussi, l'adresse locale est
> demandée, sa réponse écartée. Un script d'une page lue par Chromium peut ouvrir
> une WebSocket vers une adresse locale et écrire dans la page ce qu'elle répond :
> rien ne l'arrête. Derrière un proxy HTTP nommé dans l'environnement, qui ouvre
> lui-même les connexions, seuls les noms sont jugés, et les redirections que suit
> Mercury Parser ne sont pas contrôlées.
>
> **Les certificats TLS ne sont pas vérifiés pendant `land crawl`.** C'est un
> arbitrage assumé, pas un oubli : les sites institutionnels à certificat expiré
> ou mal configuré sont fréquents dans les corpus anciens, et les écarter
> biaiserait silencieusement l'échantillon. Conséquence : sur ce seul chemin de
> code, le serveur d'origine n'est pas authentifié cryptographiquement — une
> page stockée pourrait en principe provenir d'un intermédiaire non authentifié.
> Tous les autres chemins réseau (`land readable`, `land medianalyse`,
> `land reanalyze`, `domain crawl`, `heuristic update --fetch-missing`, et
> le repli `curl_cffi`) vérifient bien les certificats. Réactivez la
> vérification si vous collectez un jour depuis un réseau que vous ne maîtrisez pas.

> **Archivage du HTML brut (`--fullhtml`, sprint-html)** — quand l'option est
> active, le HTML brut renvoyé par la cascade est persisté dans `expression.html`
> **avant** toute étape d'extraction. Ainsi, une page téléchargée avec succès
> mais dont l'analyse par Trafilatura/BeautifulSoup a échoué (interstitiels
> Cloudflare, sites JS-only, markup cassé) est quand même archivée —
> exactement les cas pour lesquels on active généralement l'option.
> La taille stockée est plafonnée à `settings.fullhtml_max_size_kb`
> (défaut 5 MB par page) pour protéger le cache WAL de SQLite contre les
> pages pathologiques ; mettez le plafond à `0` pour le désactiver. Contrôlez
> à tout moment la taille de l'archive avec `uv run python mywi.py land list --name=X`
> (ligne `Full HTML: policy=ON — N stored (X.Y MB)`) ou directement
> en SQL :
> ```sql
> SELECT fetch_method,
>        SUM(CASE WHEN html IS NOT NULL THEN 1 ELSE 0 END) AS with_html,
>        COUNT(*) AS total
>   FROM expression WHERE land_id=?
>   GROUP BY fetch_method;
> ```

> **Astuce (Bash)** — Lancer plusieurs petits lots peut être plus rapide qu'un seul crawl géant. Sous macOS/Linux, vous pouvez boucler le crawler en une ligne :
> ```bash
> for i in {1..100}; do uv run python mywi.py land crawl --name="melenchon" --depth=0 --limit=100; done
> ```
> La boucle est une option de **débit**, pas d'exhaustivité. Jusqu'en
> 2026-09, elle était silencieusement indispensable : le découpage en lots
> utilisait `OFFSET` sur une sélection que le crawler rétrécit lui-même, si bien
> qu'une seule exécution n'atteignait qu'environ la moitié des URLs en attente
> et qu'il fallait la relancer. C'est corrigé — un seul `land crawl` visite
> désormais chaque expression en attente. Si un ancien land signale encore
> « remaining to crawl » après une exécution menée à son terme, crawlez-le
> simplement une fois de plus.

---

### 2. Récupérer le contenu lisible (pipeline Mercury Parser)

Extraire un contenu lisible de haute qualité avec le **pipeline autonome Mercury Parser**. Ce système moderne offre une extraction de contenu intelligente, avec des stratégies de fusion configurables et un enrichissement automatique des médias et des liens.

**Prérequis :** nécessite l'outil en ligne de commande `mercury-parser` — sauf pour
les pages dont le HTML brut est déjà stocké (`--fullhtml`), qui sont extraites
localement et n'atteignent jamais Mercury :
```bash
sudo npm install -g @postlight/mercury-parser
```

> **Chemin du HTML stocké.** Quand `expression.html` est disponible, le pipeline
> en extrait le contenu avec exactement le même appel Trafilatura que le crawl :
> les deux chemins ne peuvent donc pas diverger, et relancer `land readable` sur
> un land `--fullhtml` ne réécrit pas inutilement chaque page (ce qui rejouerait
> aussi la gate LLM). Jusqu'en 2026-09, ce chemin remplissait un champ interne
> que le pipeline ne lisait jamais : les pages ressortaient datées comme « lues »
> avec un corps vide. Par ailleurs, un `readable` non vide n'est jamais remplacé
> par un contenu **plus court** — le HTML stocké est plafonné par
> `settings.fullhtml_max_size_kb`, si bien que ré-extraire depuis une archive
> tronquée ne pourrait que perdre du texte.
>
> Si un land a été touché, réinitialisez le marqueur sur les pages vides et
> relancez (sauvegardez d'abord, voir [Garder le schéma de base à jour](#garder-le-schéma-de-base-à-jour)) :
> ```sql
> UPDATE expression SET readable_at = NULL
>  WHERE land_id = <id> AND html IS NOT NULL
>    AND (readable IS NULL OR readable = '');
> ```
> puis `land readable`, puis `land consolidate`.

**Commande :**
```bash
uv run python mywi.py land readable --name="MyResearchTopic" [--limit=NUMBER] [--depth=NUMBER] [--merge=STRATEGY] [--llm=true|false] [--issuecrawl]
```

| Option   | Type   | Requis | Défaut  | Description                                         |
|----------|--------|--------|---------|-----------------------------------------------------|
| --name   | str    | Oui    |         | Nom du land à traiter                               |
| --limit  | int    | Non    |         | Nombre maximal de pages à traiter lors de cette exécution |
| --depth  | int    | Non    |         | Profondeur de crawl maximale à traiter (ex. 2 = URLs de départ + 2 niveaux) |
| --merge  | str    | Non    | smart_merge | Stratégie de fusion du contenu (voir ci-dessous) : `smart_merge`, `mercury_priority` ou `preserve_existing` ; toute autre valeur est refusée avant tout travail (code de sortie `1`) |
| --llm    | bool   | Non    | false   | Activer la vérification de pertinence OpenRouter (`true` pour l'activer) |
| --issuecrawl | str | Non   | (réglage) | `TRUE` (ou seul) force l'invite d'analyse de controverse pour cette exécution, `FALSE` l'invite standard ; absent : le réglage `openrouter_issue_mode` |

**Stratégies de fusion :**

- **`smart_merge`** (défaut) : fusion intelligente selon le type de champ
  - Titres : préfère les titres les plus longs et les plus informatifs
  - Contenu : Mercury Parser est prioritaire (extraction plus propre)
  - Descriptions : conserve la version la plus détaillée
  
- **`mercury_priority`** : Mercury écrase toujours les données existantes
  - À utiliser pour une migration de données ou quand on préfère l'extraction Mercury
  
- **`preserve_existing`** : ne remplit que les champs vides, n'écrase jamais rien
  - Garde le texte, le titre et la description déjà enregistrés ; elle n'est
    pas sans perte : comme les deux autres, elle reconstruit les liens de la
    page depuis son texte final et supprime les médias que ce texte ne cite
    plus

**Fonctionnalités du pipeline :**

- **Extraction de haute qualité** : Mercury Parser assure un excellent nettoyage du contenu
- **Logique bidirectionnelle** : 
  - Base vide + contenu Mercury → remplit depuis Mercury
  - Base pleine + Mercury vide → préserve la base (s'abstient)
  - Base pleine + Mercury plein → applique la stratégie de fusion
- **Enrichissement automatique** : 
  - Extrait et rattache les fichiers médias (images, vidéos)
  - Crée des liens entre expressions à partir des URLs découvertes
  - Met à jour les métadonnées (auteur, date de publication, langue)
  - Recalcule les scores de pertinence
- **Progression** : chaque lot imprime `Processing batch <n>/<total>` sur la
  sortie standard au moment où il commence.
- **Liens après une mise à jour** : les liens d'une page mise à jour sont
  reconstruits depuis son seul texte lisible. Dès qu'une page au moins a été
  mise à jour, le passage imprime, juste avant sa ligne de bilan, une ligne
  qui nomme `land consolidate --name=<land>`, qui les extrait de nouveau, du
  HTML stocké aussi quand le land le conserve.
- **Échecs d'extraction** : une page dont aucun texte n'est obtenu, réponse
  d'erreur de Mercury comprise (une page qui répond 404), ou extraction qui
  rend un texte vide et laisse la page sans texte, est tout de même
  marquée lue (elle n'est pas retentée) et comptée dans `processed`, pas
  dans les erreurs. S'il y en a, le passage ajoute
  `[readable] <n> extraction failure(s)` après sa ligne de bilan.
- **Pages protégées** : une page qu'un chercheur a codée, corrigée, marquée
  « à revoir » ou attribuée, et qui porte un texte, n'est ni sélectionnée ni
  réécrite, quelle que soit la stratégie, y compris quand elle devient
  protégée pendant le passage. Une page marquée ou attribuée avant d'avoir
  un texte est extraite et garde ses marques : la règle du crawl.
- **Wayback** : après un échec de Mercury, la Wayback Machine est interrogée
  sauf si `crawl_fallback_archive_org = False` ; ce réglage couvre
  l'extraction comme le crawl.

**Exemples :**
```bash
# Extraction de base avec fusion intelligente (défaut)
uv run python mywi.py land readable --name="AsthmaResearch"

# Ne traiter que les 50 premières pages, avec une limite de profondeur
uv run python mywi.py land readable --name="AsthmaResearch" --limit=50 --depth=2

# Stratégie Mercury prioritaire (écrase les données existantes)
uv run python mywi.py land readable --name="AsthmaResearch" --merge=mercury_priority

# Stratégie conservatrice (ne remplit que les champs vides)
uv run python mywi.py land readable --name="AsthmaResearch" --merge=preserve_existing

# Avancé : traitement limité avec une stratégie précise
uv run python mywi.py land readable --name="AsthmaResearch" --limit=100 --depth=1 --merge=smart_merge

# Déclencher la validation OpenRouter (nécessite une configuration OpenRouter)
uv run python mywi.py land readable --name="AsthmaResearch" --llm=true

# Valider en mode analyse de controverse (mode issue) pour cette exécution
uv run python mywi.py land readable --name="AsthmaResearch" --llm=true --issuecrawl
```

**Sortie :** le pipeline fournit des statistiques détaillées, notamment :
- Nombre d'expressions traitées
- Taux de succès/d'erreur
- Nombre de mises à jour par type de champ
- Indicateurs de performance

**Remarque :** ce pipeline remplace l'ancienne fonctionnalité readable et apporte une meilleure qualité de contenu, davantage de robustesse et des stratégies de fusion souples selon les cas d'usage.

---

### 3. Capturer les métriques SEO Rank

Récupérer les métriques SEO Rank de chaque expression et stocker le JSON brut de la réponse dans la base de données.

**Prérequis :**

- Renseignez `seorank_api_key` dans `settings.py` ou exportez `MWI_SEORANK_API_KEY` avant de lancer la commande.
- Ajustez éventuellement `seorank_request_delay` pour respecter la politique de limitation de débit du fournisseur (défaut : une seconde entre deux appels).

**Commande :**
```bash
uv run python mywi.py land seorank --name="MyResearchTopic" [--limit=NUMBER] [--depth=NUMBER] [--force]
```

| Option   | Type    | Requis | Défaut  | Description |
|----------|---------|--------|---------|-------------|
| --name   | str     | Oui    |         | Land dont les expressions seront enrichies |
| --limit  | int     | Non    |         | Nombre maximal d'expressions à interroger lors de cette exécution |
| --depth  | int     | Non    |         | Restreindre aux expressions d'une profondeur de crawl donnée |
| --http   | str     | Non    | 200     | Filtrer par statut HTTP (`all` pour désactiver le filtre) |
| --minrel | int     | Non    | 1       | Ne traiter que les expressions dont la `relevance` est ≥ à cette valeur |
| --force  | boolean | Non    | False   | Récupérer à nouveau même si `expression.seorank` contient déjà des données |

**Comportement :**

- Par défaut, seules les expressions sans données SEO Rank sont sélectionnées. Utilisez `--force` pour rafraîchir les entrées existantes.
- `--http` vaut `200` par défaut ; passez `--http=all` (ou `any`) pour inclure tous les codes de statut.
- `--minrel` (entier) vaut `1` par défaut ; mettez `0` pour inclure les pages de pertinence `0`.
- `--limit` s'applique après le filtrage ; fixez-le pour garder une exécution courte pendant les tests.
- Chaque appel réussi stocke la réponse JSON telle quelle dans la colonne `expression.seorank` (champ texte).
- Les erreurs et les réponses HTTP autres que 200 sont journalisées, et la commande passe à l'URL suivante. Un `401`, `402` ou `403` (clé ou compte refusé) n'est pas retenté ; les autres statuts, les délais dépassés et les erreurs réseau sont tentés jusqu'à `seorank_max_retries` fois (3 par défaut).
- Après 5 URL de suite sans données, l'exécution s'arrête, avec `[seorank] stopped after 5 consecutive failures` avant les statistiques : le service est hors d'état ou refuse la clé.
- La clé d'API voyage dans le chemin de l'adresse appelée : aucun message n'imprime cette adresse ni le texte d'une erreur réseau, seulement le type de l'erreur et la page, la clé remplacée par `***` partout où elle pourrait figurer.
- `--limit` est le budget de l'exécution : chaque page coûte une à trois requêtes. Code de sortie `1` quand toutes les pages traitées ont échoué (rien de sélectionné est un succès). `--dry-run` est refusé, quelle que soit sa valeur hors `FALSE` (code de sortie `1`, rien n'est envoyé).

**Exemple :**
```bash
# Enrichir les 100 premières URLs de départ (profondeur 0) du land "AsthmaResearch"
uv run python mywi.py land seorank --name="AsthmaResearch" --depth=0 --limit=100

# Rafraîchir toutes les réponses stockées, quelles que soient les valeurs actuelles
uv run python mywi.py land seorank --name="AsthmaResearch" --force
```

**Astuce :** une fois les données stockées, vous pouvez les inspecter directement via SQLite (`SELECT seorank FROM expression WHERE id=…`) ou les charger en Python avec `json.loads` pour vos analyses en aval.

**Champs de la réponse (API SEO Rank) :**
- `sr_domain` – domaine auquel se rapportent les métriques.
- `sr_rank` – score SEO Rank global du fournisseur (plus la valeur est basse, plus l'autorité est forte).
- `sr_kwords` – nombre de mots-clés suivis pour lesquels le domaine est actuellement classé.
- `sr_traffic` – estimation des visites organiques mensuelles attribuées au domaine.
- `sr_costs` – coût estimé (en USD) du trafic organique, en équivalent publicitaire.
- `sr_ulinks` – nombre de liens sortants trouvés sur l'URL analysée.
- `sr_hlinks` – nombre total de liens entrants pointant vers l'URL (tous les liens HTTP).
- `sr_dlinks` – nombre de domaines référents uniques qui pointent vers l'URL.
- `fb_comments` – commentaires Facebook enregistrés pour l'URL.
- `fb_shares` – partages Facebook enregistrés pour l'URL.
- `fb_reac` – réactions Facebook (j'aime, etc.) enregistrées pour l'URL.


### 4. Analyse des médias

Analyser les fichiers médias (images, vidéos, audio) associés aux expressions d'un land. Cette commande récupère les médias, analyse leurs propriétés et stocke les résultats dans la base de données.

```bash
uv run python mywi.py land medianalyse --name=LAND_NAME [--depth=DEPTH] [--minrel=MIN_RELEVANCE]
```

| Option | Type | Requis | Défaut | Description |
|---|---|---|---|---|
| `--name` | str | Oui | | Nom du land dont les médias sont à analyser. |
| `--depth` | int | Non | 0 | N'analyser que les médias des expressions jusqu'à cette profondeur de crawl. |
| `--minrel` | int | Non | 0 | N'analyser que les médias des expressions dont la pertinence est supérieure ou égale à cette valeur. |

**Exemple :**
```bash
uv run python mywi.py land medianalyse --name="AsthmaResearch" --depth=2 --minrel=1
```

**Remarques :**
- Ce traitement télécharge les fichiers médias pour en faire une analyse détaillée.
- La configuration de l'analyse des médias (ex. `media_min_width`, `media_max_file_size`) se trouve dans `settings.py`.
- Les résultats — dimensions, taille de fichier, format, couleurs dominantes, données EXIF et empreintes — sont stockés dans la base de données.
- **Deux empreintes, deux questions.** `image_hash` est un SHA-256 des octets téléchargés et répond à la question *« est-ce le même FICHIER ? »* — réencodez un PNG à un autre niveau de compression et l'empreinte n'a plus aucun rapport. `perceptual_hash` est un dHash de 64 bits et répond à la question *« est-ce la même IMAGE ? »* — une photo reprise par un autre média après une recompression ou un redimensionnement garde une empreinte proche, ce qui permet de mesurer la circulation des images dans un corpus. Jusqu'en 2026-09, seule la première existait, sous un commentaire et une documentation qui la qualifiaient de « perceptuelle ».
- **`perceptual_hash` est NULL sur tout ce qui a été analysé avant la migration 016.** Cette empreinte ne peut pas être remplie rétroactivement depuis la base de données — les octets ne sont pas stockés. Lancez `uv run python mywi.py db migrate`, puis `uv run python mywi.py land reanalyze --name=LAND` pour la remplir. Cela retélécharge un fichier par média : sur un gros land, procédez par étapes avec `--limit`.
- **Vos mesures survivent à `land consolidate`.** Depuis 2026-09, la consolidation réconcilie les lignes de médias par URL au lieu de les supprimer puis de les recréer : les médias analysés conservent donc leur `id` et leurs colonnes d'enrichissement.
- `land readable` (Mercury) ne voit que **les images markdown**. Les médias vidéo, audio et `<img>` HTML découverts par le crawl sont toujours supprimés sur ce chemin — c'est antérieur au travail de réconciliation et inchangé. Lancez `land consolidate` après `land readable` si vous devez les récupérer.

**Verbes de maintenance des médias :**

```bash
# Statistiques agrégées : totaux, formats, tranches de dimensions/tailles, doublons par hash
uv run python mywi.py land media_stats --name=LAND_NAME [--near=5]

# Dry-run pur : compte + jusqu'à 20 URLs d'exemple de médias non conformes (rien n'est supprimé)
uv run python mywi.py land preview_deletion --name=LAND_NAME [--minwidth=N] [--minheight=N] [--maxsize=MB]

# Re-analyse des médias (jamais analysés / en erreur d'abord) ;
# --suppress supprime les médias non conformes APRÈS confirmation, --force sans elle
uv run python mywi.py land reanalyze --name=LAND_NAME [--limit=N] [--minwidth=N] [--minheight=N] [--maxsize=MB] [--suppress [--force] [--expect=N]]
```

Avec `--suppress`, la question vient après la re-analyse, qui compte les
médias à supprimer : `This will DELETE <n> non-conforming media from land
'<name>'. Type 'Y' to proceed:`. Toute autre réponse que `Y` imprime
`Aborted`, ne supprime rien et sort en code `1`. `--force` les supprime sans
poser la question et ne lit rien sur stdin. `land reanalyze` ne lit pas
`--dry-run` : `land preview_deletion` avec les mêmes critères compte les
médias analysés qui y échouent, tels que mesurés avant la re-analyse.

Pour supprimer exactement ce que l'aperçu a compté, donner son compte :
`--suppress --expect=N` n'analyse rien de nouveau, et ne supprime rien (code
`1`) quand les médias non conformes ne sont plus `N`.

`land medianalyse` et `land reanalyze` finissent par le nombre d'échecs
(`[medianalyse] 3 failed`, `[reanalyze] 3 failed`), chaque motif gardé dans
`analysis_error`. Un téléchargement qui n'apporte rien n'efface aucune mesure
déjà prise ; une réussite ultérieure efface le motif. Une vidéo ou un fichier
audio compte toujours comme un échec : seules les images sont mesurées.

Les critères par défaut viennent de `settings.media_min_width`, `media_min_height`
et `media_max_file_size`. Une largeur, une hauteur ou une taille restée
inconnue (NULL : une vidéo, un fichier audio, un SVG, un téléchargement
échoué) n'est pas jugée : `land preview_deletion` ne compte pas ce média et
`land reanalyze --suppress` le garde. Une valeur connue hors de sa limite
compte toujours, quelles que soient les autres.

---

### 5. Crawler les domaines

Récupérer des informations sur les domaines identifiés à partir des expressions ajoutées aux lands.

```bash
uv run python mywi.py domain crawl [--limit=NUMBER] [--http=HTTP_STATUS_CODE]
```

| Option   | Type   | Requis | Défaut  | Description                                                                 |
|----------|--------|--------|---------|-----------------------------------------------------------------------------|
| --limit  | int    | Non    |         | Nombre maximal de domaines à crawler lors de cette exécution                |
| --http   | str    | Non    |         | Re-crawler uniquement les domaines qui ont précédemment abouti à cette erreur HTTP (ex. 503). `ERR` correspond à **tous** les statuts d'échec (`ERR_*`, `ARC_NO_HTML`, `REQ_NO_HTML`, `000`) |

**Exemples :**
```bash
uv run python mywi.py domain crawl
uv run python mywi.py domain crawl --limit=5
uv run python mywi.py domain crawl --http=404
uv run python mywi.py domain crawl --http=ERR   # relancer tous les domaines en échec
```

Un titre, une description ou des mots-clés corrigés à la main dans MyWebAPI (une ligne de `journal` sur le domaine) sont gardés : le crawl remplit les autres champs et consigne le statut HTTP. Les domaines lus il y a le plus longtemps passent en premier : une exécution bornée reprend là où la précédente s'est arrêtée.

---

## Exporter les données

Exportez les données de vos lands ou de vos tags pour les analyser dans d'autres outils.

### 1. Exporter les données d'un land

Exportez les données d'un land dans différents formats.

`pagecsv` et `pagegexf` incluent tous les champs SEO Rank stockés dans `expression.seorank` ; les valeurs manquantes ou `unknown` sont exportées sous la forme `na`.


```bash
uv run python mywi.py land export --name="MyResearchTopic" --type=EXPORT_TYPE [--minrel=MINIMUM_RELEVANCE]
```

| Option   | Type   | Requis | Défaut | Description                                                                 |
|----------|--------|--------|--------|-----------------------------------------------------------------------------|
| --name   | str    | Oui    |        | Nom du land à exporter                                                      |
| --type   | str    | Oui    |        | Type d'export (voir ci-dessous)                                             |
| --minrel | int    | Non    |        | Pertinence minimale des expressions incluses dans l'export                  |

Un export qui n'écrit aucun enregistrement affiche `No records to export,
check crawling state or lower minimum relevance threshold` et sort en `1`.
Le fichier est écrit quand même : vide, ou réduit à son en-tête, ou
`{"nodes": [], "links": []}` pour les deux graphes JSON.

Le fichier est écrit dans le dossier de données sous le nom
`export_land_<land>_<type>_<horodatage>` suivi de l'extension de son type :
`.csv` pour les types CSV, les trois types `pseudolinks*` compris, `.gexf`,
`.json`, et `.zip` pour `corpus` et `htmldump`. Dans le nom du land, une barre
oblique, une barre inverse ou un caractère de contrôle devient `_`, et le nom est
coupé quand celui d'un fichier dépasserait 255 octets. La ligne de succès,
`Successfully exported <n> records to <chemin>`, affiche le chemin écrit.
`nodelinkcsv` et `corpus` écrivent plusieurs fichiers à partir de cette
base, `<base>_<partie>.csv` et `<base>_<nnnnn>.zip` : leur ligne affiche la
base suivie du motif de ces noms, `<base>_*.csv` ou `<base>_*.zip`.

**Valeurs d'EXPORT_TYPE :**
- `pagecsv` : CSV des pages
- `pagegexf` : graphe GEXF des pages — **arêtes inter-domaines uniquement**. Une arête entre deux pages du même site est écartée, alors que `nodelinkcsv` (`*_pageslinks.csv`) et `pagesjson` la conservent. C'est délibéré (une carte de pages dans Gephi se lit en général pour la circulation entre sites), mais cela signifie que le GEXF et le CSV d'un même land ne portent pas le même nombre d'arêtes : utilisez `nodelinkcsv` ou `pagesjson` pour le graphe de pages complet.
- `fullpagecsv` : CSV avec le contenu complet des pages
- `nodecsv` : CSV des nœuds
- `nodegexf` : graphe GEXF des nœuds
- `mediacsv` : CSV des liens de médias
- `corpus` : corpus de texte brut
- `pseudolinks` : CSV des paires sémantiques de paragraphes (expression source/cible, domaine, indices de paragraphe, score de relation, confiance, extraits)
- `pseudolinkspage` : CSV des pseudolinks agrégés au niveau des pages (expression↔expression). Colonnes : Source_ExpressionID, Target_ExpressionID, Source_DomainID, Target_DomainID, PairCount, EntailCount, NeutralCount, ContradictCount, AvgRelationScore, AvgConfidence.
- `pseudolinksdomain` : CSV des pseudolinks agrégés au niveau des domaines (domaine↔domaine). Colonnes : Source_DomainID, Source_Domain, Target_DomainID, Target_Domain, PairCount, EntailCount, NeutralCount, ContradictCount, AvgRelationScore, AvgConfidence. Les paires intra-domaine (self-loops dans le graphe de domaines) sont exclues.
- `nodelinkcsv` : produit 4 fichiers CSV pour une analyse de réseau complète :
  - `*_pagesnodes.csv` : nœuds expressions avec tous les champs (id, url, domain_id, domain_name, title, description, keywords, lang, relevance, depth, http_status, created_at, published_at, fetched_at, approved_at, readable_at, validllm, validmodel) + colonnes SEO Rank dynamiques (sr_rank, sr_traffic, fb_shares, etc.)
  - `*_pageslinks.csv` : tous les liens entre expressions (source_id, source_url, source_domain_id, target_id, target_url, target_domain_id, context, dom, **kind**). Les self-loops (source = cible) ne sont jamais exportés. `kind` est la zone structurelle du lien (`body`, `nav`, `toc`, `reco`, `ref`) — voir **Profils de liens** ci-dessous ; les lignes écrites avant la migration 014 n'ont pas de kind et sont exportées comme `body`.
  - `*_domainnodes.csv` : nœuds domaines avec agrégations (id, name, title, description, http_status, nbexpressions, average_relevance, first_expression_date, last_expression_date)
  - `*_domainlinks.csv` : liens inter-domaines agrégés (source_domain_id, source_domain_name, target_domain_id, target_domain_name, link_count)
  - Avec `--fullhtml=TRUE` (nécessite un land crawlé avec `--fullhtml`), émet les 4 fichiers `*fullhtml.csv` **à la place** des 4 de base — le flag *bascule* le réseau exporté (il ne s'ajoute pas) : lancez donc un export séparé sans lui pour obtenir aussi le réseau MyWI. Ces fichiers forment le **réseau de liens brut**, reconstruit à partir de *tous* les `<a href>` de `expression.html` (réseau fermé — cibles restreintes aux pages du corpus qualifiées par `--minrel`). `*_pageslinksfullhtml.csv` utilise les colonnes Gephi `Source,Target,Weight` (Weight laissé vide), plus `weightbody` (`1` si l'arête existe dans `ExpressionLink`), `weighthtml` (multiplicité des ancres brutes pour les arêtes trouvées seulement dans le HTML stocké) et `citation` (`1` si le lien apparaît dans le markdown `readable` de la page source — une citation écrite dans le texte par l'auteur ; `0` pour les liens de navigation, de pied de page ou raw-only, ou quand le readable est absent) ; `*_domainlinksfullhtml.csv` utilise `in_mwi` + `out_mwi`. Cela permet de comparer le réseau de liens de *citation* de MyWI (`ExpressionLink`, issu du contenu lisible) au réseau *toute la page* d'un crawler classique. L'export affiche un rapport de couverture en trois volets (raw∩mywi / raw\mywi / mywi\raw). Sans HTML stocké, les fichiers sont émis vides (en-tête seul) avec un avertissement.
- `nodesjson` : graphe de **domaines** sous forme de fichier JSON force-graph `{nodes, links}` (pour `react-force-graph`, D3, Sigma). Un nœud par domaine portant au moins une expression de `relevance >= minrel`, avec 9 champs analytiques (`id, name, title, description, keywords, nbexpressions, average_relevance, first_expression_date, last_expression_date`) **plus** `corpus` — un tableau trié des expressions de ce domaine, chacune un objet imbriqué `{title, urlarticle, description, published_at}`. Les liens sont des arêtes inter-domaines orientées, avec `value` = nombre de liens page à page. La sortie est déterministe. Conforme à `docs/graph.schema.json`.
- `pagesjson` : graphe de **pages** sous forme de fichier JSON force-graph `{nodes, links}`. Un nœud par `Expression` avec les champs de `pagecsv` (moins `depth`/`readable`), `tags` en tableau trié et `seorank` en objet imbriqué (`{}` s'il est absent). Les valeurs absentes sont des `null` JSON (et non la sentinelle `na` du CSV). Les liens sont les arêtes page à page du réseau fermé `minrel` (intra-domaine conservé, pas d'agrégation, self-loops exclus). La sortie est déterministe. Conforme à `docs/graph.schema.json`.
- `selectioncsv`, `fullselectioncsv` : les colonnes de `pagecsv` et de `fullpagecsv` pour des pages choisies seulement. `--path=FICHIER` est obligatoire et donne leurs numéros, un par ligne. `--minrel` ne s'applique pas : une page choisie est exportée quelle que soit sa pertinence, même absente. La commande affiche `Selection: <n> asked, <k> exported, <m> not in the land`. Un fichier absent, vide ou mal formé n'exporte rien et sort avec `1` ; les autres types refusent `--path`.
- `htmldump` (sprint-html E) : archive zip du HTML brut stocké via
  `--fullhtml`. Contient un `{expression_id}.html` par expression dont
  `html IS NOT NULL`, plus un `manifest.csv` listant
  `id, url, http_status, fetch_method, fetched_at, relevance, size_bytes`
  pour les outils de réplication en aval. Ignore les expressions sans HTML stocké ;
  respecte `--minrel` comme les autres exports.

**Exemples :**
```bash
uv run python mywi.py land export --name="AsthmaResearch" --type=pagecsv
uv run python mywi.py land export --name="AsthmaResearch" --type=corpus --minrel=0.7
uv run python mywi.py land export --name="AsthmaResearch" --type=pseudolinks
uv run python mywi.py land export --name="AsthmaResearch" --type=pseudolinkspage
uv run python mywi.py land export --name="AsthmaResearch" --type=pseudolinksdomain
uv run python mywi.py land export --name="AsthmaResearch" --type=nodelinkcsv --minrel=1
uv run python mywi.py land export --name="AsthmaResearch" --type=nodelinkcsv --fullhtml=TRUE --minrel=1  # réseau brut seul (omettre le flag pour les 4 de base)
uv run python mywi.py land export --name="AsthmaResearch" --type=nodelinkcsv --link-profile=all  # conserve tous les kinds de liens
uv run python mywi.py land export --name="AsthmaResearch" --type=nodelinkcsv --minrel=1 --resolve-twins=TRUE  # rattache les liens enregistrés sur des jumelles d'URL
```

#### Profils de liens (`--link-profile`)

Chaque lien porte un **kind structurel** qui indique où il se situe dans la page
source : `body` (le fil principal du texte), `nav` (menus, en-têtes, pieds de
page), `toc` (sommaires et grilles d'ancres), `reco` (blocs de recommandation),
`ref` (blocs de références). Le kind est décidé uniquement par des règles
**structurelles** déterministes — position DOM, ancêtres de sectionnement,
densité d'ancres, part de prose —, jamais par les mots de la page : elles valent
donc pour toutes les langues.

| profil | kinds exportés |
|---|---|
| `citation` (défaut) | `body`, `ref` |
| `citation+reco` | `body`, `ref`, `reco` |
| `all` | tous les kinds |

Les blocs de références sont **conservés** par défaut : ce sont des citations,
et les exclure coûte bien plus en citations perdues qu'il ne rapporte en bruit
retiré.

Deux choses ne changent jamais avec le profil : les lignes sans kind (écrites
avant la migration 014) sont toujours traitées comme `body`, et le **réseau
toute la page** (`*pageslinksfullhtml.csv`) n'est **jamais filtré** — c'est le
comparateur qui sert à juger le réseau body ; le filtrer supprimerait donc la
mesure.

Redéfinissez les profils dans `settings.py` via `link_profiles`. Les natures sont `body`,
`nav`, `toc`, `reco` et `ref` ; un export qui filtre ses liens refuse un profil qui en
nomme une autre.

#### Rattachement des jumelles d'URL (`--resolve-twins`)

Le crawl rattache un lien à une fiche par égalité **exacte** de l'URL
normalisée, et la normalisation conserve le slash final par défaut
(`trailing_slash = "preserve"`). Un lien de corps de texte écrit
`https://site.org/page/` alors que la page du corpus est `https://site.org/page`
est donc enregistré vers une seconde fiche, une **jumelle** d'URL jamais crawlée
(pertinence NULL). Le réseau fermé de l'export écarte cette arête, tandis que la
passe HTML brute de `--fullhtml`, qui résout les liens par une correspondance
tolérante à trois clés (URL normalisée ; URL en minuscules sans slash final ;
hôte sans `www` plus chemin), retrouve le même lien et le classe comme lien du
seul HTML brut (`weightbody = 0`, `citation = 1`).

`--resolve-twins=TRUE` (`nodelinkcsv` seulement) applique cette même
correspondance aux liens de corps de texte, sur le même périmètre :

- toute ligne d'`ExpressionLink` dont la source passe `--minrel` mais pas la
  cible est rattachée à la page du corpus que désigne son URL (variante de slash
  final, de `www`, de `http`/`https` ou de casse du chemin) ;
- une cible que la correspondance ne sait pas placer (aucune correspondance, ou
  clé partagée par deux pages du corpus) reste dehors ; un rattachement qui
  retombe sur la page source est écarté comme boucle ;
- quand une arête directe et une ou plusieurs jumelles aboutissent à la même
  paire (source, cible), **une seule** arête est conservée : le meilleur kind
  d'abord (`body` > `ref` > `reco` > `toc` > `nav`), la ligne directe avant la
  jumelle en cas d'égalité ; la ligne retenue fournit `context` et `dom` ;
- `--link-profile` filtre le kind **retenu** dans `*_pageslinks.csv` et
  `*_domainlinks.csv` ; `*_pageslinksfullhtml.csv` n'est toujours jamais filtré ;
- les fichiers de nœuds ne changent pas : le périmètre du réseau fermé est le
  même.

L'option lit la base et n'y écrit jamais. Sans elle (défaut `FALSE`), la sortie
est la sortie historique, octet pour octet. L'export affiche le nombre d'arêtes
rattachées. Sur un export `--fullhtml`, une arête `weightbody = 0` portant
`citation = 1` signale une jumelle non résolue ; avec l'option, il ne doit plus
y en avoir.

```bash
uv run python mywi.py land export --name="AsthmaResearch" --type=nodelinkcsv --minrel=1 --resolve-twins=TRUE
uv run python mywi.py land export --name="AsthmaResearch" --type=nodelinkcsv --minrel=1 --fullhtml=TRUE --resolve-twins=TRUE
```

```bash
uv run python mywi.py land export --name="AsthmaResearch" --type=nodesjson --minrel=1  # graphe de domaines JSON force-graph
uv run python mywi.py land export --name="AsthmaResearch" --type=pagesjson --minrel=1  # graphe de pages JSON force-graph
uv run python mywi.py land export --name="AsthmaArchive"  --type=htmldump --minrel=1
```

---

### 2. Exporter les données des tags

Exportez les données fondées sur les tags d'un land.

```bash
uv run python mywi.py tag export --name="MyResearchTopic" --type=EXPORT_TYPE [--minrel=MINIMUM_RELEVANCE]
```

| Option   | Type   | Requis | Défaut | Description                                                                 |
|----------|--------|--------|--------|-----------------------------------------------------------------------------|
| --name   | str    | Oui    |        | Nom du land dont on exporte les tags                                        |
| --type   | str    | Oui    |        | Type d'export (voir ci-dessous)                                             |
| --minrel | int    | Non    | 1      | Pertinence minimale de la page qui porte un extrait tagué                   |

**Valeurs d'EXPORT_TYPE :**
- `matrix` : matrice de co-occurrence des tags
- `content` : contenu associé aux tags

`--minrel` est un entier, `1` par défaut. Un extrait est exporté quand la
page qui le porte a une pertinence égale ou supérieure au seuil ; un
extrait porté par une page en dessous, ou par une page sans pertinence, est
écarté, et compté ; de même un extrait dont le tag a perdu son tag parent,
qui n'a pas de chemin sous lequel s'écrire. La commande affiche la ligne de `land export`,
`Successfully exported <n> records to <chemin>`, où `n` compte les lignes
du fichier (une par page pour `matrix`, une par extrait pour `content`),
puis les extraits du land que le seuil a gardés et écartés :
`Tagged content: <k> exported, <l> left out by --minrel=<m>`. Sans ligne à
écrire, elle affiche `No records to export, check tagging state or lower
minimum relevance threshold` et la même ligne `Tagged content`, et sort en
`1` ; le fichier ne contient que son en-tête. `--minrel=0` fait entrer les
pages de pertinence 0, non les pages sans pertinence.

`--type=citations` écrit une ligne par extrait avec sa source : `citation_id,
tag_id, tag, tag_path, content, expression_id, title, url, domain_id,
domain_name, published_at, relevance, from_char, to_char, anchor, coded_at,
coded_by`. Une valeur absente est vide, un zéro vaut `0`. Avec
`--path=FICHIER`, les numéros du fichier, un par ligne, remplacent le seuil :
ces extraits et aucun autre, avec un `tag_path` vide quand l'étiquette a perdu
sa racine, et la ligne `Selection: <n> asked, <k> exported, <m> not in the
land` à la place de `Tagged content`.

**Exemples :**
```bash
uv run python mywi.py tag export --name="AsthmaResearch" --type=matrix
uv run python mywi.py tag export --name="AsthmaResearch" --type=content --minrel=1
```

---

## Mettre à jour les domaines depuis les réglages d'heuristiques

Regroupe le domaine de chaque expression à l'aide de la **table unifiée des
heuristiques de plateformes** (`mwi/platform_heuristics.py`, 144 entrées
**hébergeurs** — éditeurs exclus ; `{host: {"url", "html"}}` ;
surcharge via `settings.platform_heuristics`). Elle remplace le dictionnaire plat
`settings.heuristics`. **Seules les plateformes listées sont regroupées** ; tout
autre hôte garde son netloc nu.

```bash
# Règles URL sur les plateformes listées (sûr — jamais de re-baseline global)
uv run python mywi.py heuristic update --land=LAND

# Aperçu sans écrire
uv run python mywi.py heuristic update --land=LAND --dry-run

# Résout les plateformes listées depuis le HTML de la page (signal déclaratif par plateforme)
uv run python mywi.py heuristic update --land=LAND --html

# Land sans fullhtml : récupère le HTML manquant à la volée (--limit est obligatoire)
uv run python mywi.py heuristic update --land=LAND --html --fetch-missing --limit=500
```

Options :

- `--land=LAND` — restreint à un land. `--limit=N` — plafonne le nombre d'expressions
  traitées (ou de récupérations avec `--fetch-missing`). `--dry-run` — aperçu, n'écrit rien.
- `--html` — résout l'entité éditoriale d'une plateforme listée depuis le HTML de la
  page, via son signal déclaratif (`ldjson_author` / `canonical` / `og_url` /
  `rel_author` / `ldjson_publisher`), au lieu de l'URL.
- `--fetch-missing` — avec `--html`, récupère à la volée le HTML des pages d'hôtes
  listés qui n'ont pas de HTML stocké. **Exige un `--limit` explicite** ; le HTML est
  utilisé, pas persisté.

Aucune migration de base n'est nécessaire.

### Reconstruction complète du corpus (récupération / re-baseline)

`heuristic update` ne touche que les plateformes listées. Pour recalculer le
domaine de **toutes** les expressions depuis leur URL (par ex. pour nettoyer les
résidus de chemins de section laissés par un ancien état des heuristiques),
utilisez l'outil de reconstruction autonome — dry-run par défaut, `--apply` pour
écrire, par lots et à partir de l'URL seule (sans réseau) :

```bash
uv run python scripts/reconstruct_domains.py --name=LAND --db=data/mwi_x.db
uv run python scripts/reconstruct_domains.py --name=LAND --db=data/mwi_x.db --apply
```

## Pipeline de consolidation des lands

Le pipeline `land consolidate` sert à recalculer et à réparer la structure interne d'un land après que la base a été modifiée par des applications tierces (comme MyWebClient) ou par des scripts externes.

**Objectif :**  
- Recalcule le score de pertinence de chaque page crawlée (expressions dont `fetched_at` n'est pas nul).
- Ré-extrait et reconstruit tous les liens sortants (ExpressionLink) de ces pages.
- **Réconcilie** les médias (Media) par URL au lieu de les reconstruire : un média encore référencé par la page garde sa ligne — même `id`, mêmes mesures (dimensions, EXIF, empreintes, couleurs dominantes) —, un média disparu du contenu est supprimé, et un nouveau est ajouté. Avant 2026-09, chaque consolidation effaçait puis recréait ces lignes : les douze colonnes d'enrichissement revenaient à NULL et l'`id` changeait, ce qui cassait silencieusement les jointures externes sur `mediacsv.id` (mwiR). Si vos mesures ont été perdues ainsi, `land medianalyse` (ou `land reanalyze`) les recalcule.
- Ajoute les documents manquants référencés par des liens.
- Reconstruit le graphe de liens, en remplaçant toute donnée périmée ou incohérente.
- **Respecte les verdicts LLM stockés** : après le recalcul lexical, toute expression avec `validllm='non'` garde `relevance=0` — la consolidation ne ressuscite jamais une page que le LLM a rejetée auparavant (`validllm='oui'` ou NULL applique le score lexical comme avant). Sans `--llm=true`, le verdict est relu au moment d'écrire la page : un verdict posé par un autre processus pendant la passe (un `land llm validate`, par exemple) est celui qui décide du score. Le garde de langue du crawl tient aussi : une page dont la langue détectée est hors des langues du land garde `relevance=0`, et `--llm=true` ne l'envoie pas au LLM.

**Quand l'utiliser :**  
- Après avoir importé ou modifié des données dans la base avec des outils externes (par ex. MyWebClient).
- Pour rétablir la cohérence si les liens ou les médias ne correspondent plus au contenu réel des pages.

**Commande :**
```bash
uv run python mywi.py land consolidate --name=LAND_NAME [--limit=LIMIT] [--depth=NbDEEP] [--minrel=MIN_RELEVANCE] [--llm=true|false] [--issuecrawl]
```
- `--name` (obligatoire) : nom du land à consolider.
- `--limit` (facultatif) : nombre maximal de pages à traiter.
- `--depth` (facultatif) : ne traite que les pages à la profondeur de crawl indiquée.
- `--minrel` (facultatif) : ne traite que les pages dont la pertinence est ≥ cette valeur.
- `--ids` (facultatif) : ne traite que ces pages, de 1 à 500 numéros séparés
  par des virgules (doublons écartés), selon les mêmes règles, avec le même
  traitement et le même bilan. La commande est refusée avant toute écriture
  si la liste est vide ou dépasse 500, si un numéro n'est pas une page du
  land, et avec `--minrel`, qui filtrerait sur une pertinence peut-être
  périmée. Elle sert à recalculer les pages dont une correction a rendu la
  pertinence périmée (`expressiontext.relevance_stale = 1`) : leur indicateur
  revient à 0.
- `--llm` (facultatif, défaut `false`) : si `true`, relance la gate de pertinence OpenRouter par expression (même idiome que `land readable --llm=true`), rafraîchit `validllm`/`validmodel`, puis applique la règle de verdict ci-dessus. Si OpenRouter n'est pas configuré, le flag est ignoré avec un avertissement et la consolidation continue sans LLM (en respectant toujours les verdicts stockés). Utilisez `--limit`/`--depth`/`--minrel` pour borner les appels au LLM.
- `--issuecrawl` (facultatif) : avec `--llm=true`, `TRUE` (ou seul) force la gate en mode « analyse de controverse » pour cette exécution, `FALSE` l'invite standard (les deux prennent le pas sur la valeur par défaut du réglage `openrouter_issue_mode`).

**Exemple :**
```bash
uv run python mywi.py land consolidate --name="AsthmaResearch" --depth=0

# Revalider avec la gate LLM pendant la consolidation
uv run python mywi.py land consolidate --name="AsthmaResearch" --llm=true --limit=200

# Idem, en mode analyse de controverse
uv run python mywi.py land consolidate --name="AsthmaResearch" --llm=true --issuecrawl

# Recalculer trois pages seulement (pertinence, liens et médias)
uv run python mywi.py land consolidate --name="AsthmaResearch" --ids=12,40,41
```

La consolidation n'écrit jamais le texte d'une page (`readable`), ni son
titre, ni sa description, ni ses dates.

**Remarques :**
- Seules les pages déjà crawlées (`fetched_at` renseigné) sont concernées.
- **Tout ou rien, page par page.** Chaque expression est d'abord entièrement préparée (pertinence, extraction des liens, gate LLM facultative), et seulement ensuite réécrite dans une transaction unique et courte. Si quoi que ce soit échoue en cours de route — base verrouillée, incident disque, Ctrl-C —, la page garde ses liens, médias et métadonnées précédents au lieu d'en être dépouillée. La consolidation est aussi désormais exhaustive en une seule passe, y compris avec `--minrel` (elle sautait auparavant environ un quart des pages sur lesquelles elle filtrait).
- La consolidation n'appelle **pas** le LLM par défaut ; elle se contente de respecter les verdicts déjà stockés, sauf si `--llm=true` est passé.
- Pour chaque page, le nombre de liens et de médias extraits est affiché.
- Ce pipeline est particulièrement utile après des imports massifs, des migrations, ou avec des clients tiers qui ne maintiennent pas forcément tous les invariants de MyWI.

---

## Pipeline de normalisation des URLs

Toute URL ingérée par MWI (URLs de départ, résultats SerpAPI, liens extraits au
moment du crawl, liens issus de Mercury Parser) passe par `mwi.url_normalizer.normalize_url`
**avant** d'être insérée en base. Cela garantit une forme canonique unique par
page logique et évite les Expressions en double dues aux variantes d'URL
(snapshots Wayback, paramètres de pistage, ancres, casse de l'hôte).

**Configuration** — voir `settings.url_normalization` (et `settings-example.py`).
Défauts conservateurs : `unwrap_archive`, `lowercase_host`, `strip_trackers`,
`normalize_query_order` sont à ON ; `force_https`, `strip_www`,
`strip_mobile_subdomain` sont à OFF (activation explicite requise via les
variables d'environnement `MWI_URL_FORCE_HTTPS=true`, `MWI_URL_STRIP_WWW=true`,
`MWI_URL_STRIP_MOBILE=true`).

**Provenance** — quand la normalisation modifie l'URL, la forme d'origine est
conservée dans `Expression.original_url` (NULL sinon). Permet l'audit
rétrospectif sans relancer le crawl.

**Normalisation rétroactive** — les Lands créés avant ce pipeline peuvent être
mis à jour avec :

```bash
# Toujours sauvegarder d'abord !
# Sauvegarde compatible WAL. Un simple `cp data/mwi.db` NE suffit PAS : la base
# tourne en mode WAL, les transactions validées vivent donc dans data/mwi.db-wal
# jusqu'à un checkpoint — copier le seul fichier principal peut les perdre.
sqlite3 data/mwi.db ".backup data/mwi.db.bak_$(date +%Y%m%d_%H%M%S)"

# Aperçu (aucune écriture en base)
uv run python mywi.py land normalize --name=LAND_NAME --dry-run --verbose

# Application de ce plan précis : l'aperçu se termine par son empreinte
uv run python mywi.py land normalize --name=LAND_NAME --expect=EMPREINTE

# Application + remise à zéro de http_status pour que les URLs renommées soient recrawlées la fois suivante
# (l'aperçu et l'application prennent le même --reset-status et le même --limit)
uv run python mywi.py land normalize --name=LAND_NAME --reset-status --expect=EMPREINTE

# Exporte la correspondance old_id -> new_id (produite aussi en --dry-run)
uv run python mywi.py land normalize --name=LAND_NAME --dry-run --mapping-out=plan.csv
```

`--mapping-out`, `--report` et `--manifest` écrivent un fichier neuf : un
fichier déjà présent est refusé avant tout travail, quel que soit son contenu.

**Une application est relue.** Une fusion supprime une page et ne s'annule
pas. L'aperçu se termine par `[dry-run] --expect=<empreinte> binds the run to
this plan`. L'empreinte couvre chaque renommage, chaque fusion, et le nombre de
médias, de paragraphes, d'embeddings, de similarités, d'extraits tagués et de
liens de chaque page supprimée. Sans `--expect`, la commande pose la question
dans un terminal, après les comptes, ceux des suppressions compris ; toute
réponse autre que `Y` ne change rien.

Une application relue de l'une ou l'autre façon est **une seule transaction
d'écriture**. Le plan est refait sous le verrou : s'il a changé entre-temps,
l'application n'écrit rien, imprime `Refused: the plan is not the one expected`
et sort en `1`. Interrompue (Ctrl-C, disque plein), elle laisse le land tel
qu'il était ; un Ctrl-C pendant l'enregistrement final arrive trop tard, le
passage est enregistré et le fichier de `--mapping-out` est là. Aucun autre programme ne peut écrire dans la base pendant ce
temps, environ quatre secondes pour mille changements et six minutes pour cent
mille ; `--limit` découpe un gros land en passages plus courts.

`--force` saute la question ; chaque changement est alors une transaction à lui
seul, et une interruption garde ceux qui sont faits. Un programme qui ne donne
ni l'un ni l'autre, sans terminal, est refusé, code `1` : `Refused: the plan was
not reviewed, give the --expect of its dry run, or --force`.

**Ce que fait `land normalize`** — les Expressions sont planifiées par groupe
d'URL canonique (toutes les variantes qui convergent vers la même cible
appartiennent à un même groupe) :

- Si la forme canonique n'est présente sur **aucune** ligne : la **variante la
  plus riche est promue** (html > readable > relevance > fetched_at >
  plus petit id) — UPDATE en place, `original_url` rempli — et les autres
  variantes du groupe y sont fusionnées. Cela traite les variantes http/https,
  www et slash final lorsque les règles correspondantes viennent d'être
  activées (une application relue ne laisse jamais deux lignes partager la
  même URL).
- Si la forme canonique **est** déjà une Expression : chaque variante y est
  fusionnée — remappage de tous les `ExpressionLink` (entrants et sortants)
  vers la canonique, suppression des self-loops et des doublons préexistants,
  **remplissage des champs de contenu vides de la canonique** (`html`,
  `readable`, `title`, métadonnées, verdict LLM sous forme de paire
  `(validllm, validmodel)` ; `depth` prend le minimum ; `relevance` n'est pas
  touchée — lancez `land consolidate` ensuite pour la recalculer) à partir du
  doublon, sans jamais écraser un champ non vide, puis DELETE de l'Expression
  redondante (la CASCADE supprime ses Media et Paragraph).
- **Un doublon protégé n'est pas fusionné.** Un doublon est protégé quand
  il porte des extraits tagués, a été corrigé, est marqué à revoir ou est
  attribué (depuis la migration 018 ; avant elle, les extraits seuls). Les
  extraits tagués (`TaggedContent`) sont des annotations manuelles : rien ne
  peut les recalculer, et leurs positions visent le texte lisible du doublon
  lui-même. Ce doublon garde son URL, ses liens et ses extraits, et reste hors
  du fichier de `--mapping-out`. Le bilan le compte sur la ligne
  `Merges skipped (annotated duplicate): N`, en `--dry-run` comme à
  l'application, et `--verbose` nomme chaque ligne conservée (`KEEP <url>`).
  Le land garde cette page en double et chaque passe suivante la recompte ;
  aucune option ne force la fusion. Ce doublon sort du plan avant que
  `--limit` ne s'applique : la ligne d'analyse compte les fusions possibles
  et, à part, les doublons annotés conservés, et la limite ne porte que sur
  les premières. Les extraits sont recomptés au début de chaque fusion : un
  doublon qu'un autre processus a annoté depuis l'analyse est conservé lui
  aussi.
- **Ce que la cascade détruit, et ce qui le rétablit.** `Media` revient avec
  `land consolidate` (et `land medianalyse` pour les mesures) ; `Paragraph` /
  embeddings / similarités reviennent avec `embedding generate` puis
  `embedding similarity`. (Cette page affirmait jusqu'en 2026-09 que la
  consolidation reconstruisait aussi Paragraph et TaggedContent ; elle n'a
  jamais touché ni à l'un ni à l'autre.)
- **Une adresse de la corbeille n'est reprise par aucune page.** Un
  renommage vers une adresse retirée du land ou exclue (`land remove`,
  `land purge`) est refusé, de même qu'une promotion avec les fusions de son
  groupe dans la gagnante ; la page garde son URL. Le bilan ajoute
  `[normalize] <n> rename(s) refused (address in the trash)`, en `--dry-run`
  comme à l'application, et `--verbose` nomme chacun (`REFUSE <url>`). La
  corbeille est relue au moment de chaque renommage. Ses adresses sont
  comparées sous leur forme normalisée : la corbeille garde l'adresse brute
  de la page retirée.
- **La correspondance dit ce qui a été fait.** Une application relue l'écrit à
  côté du fichier nommé (`map.partial.csv` pour `map.csv`) et lui donne son nom
  une fois tout enregistré : un passage refusé, ou interrompu avant cela, ne
  laisse pas de `map.csv`. Un fichier `.partial` est ce qu'a laissé un passage
  tué ; le suivant s'arrête plutôt que de l'écraser. Sa première ligne dit si ce
  passage a été enregistré. `old_id` et `new_id` diffèrent : il l'a été si le land
  n'a plus de page `old_id`. Ils sont égaux : il l'a été si cette page porte
  l'adresse `canonical_url`. Enregistré, donnez son nom au fichier ; sinon,
  supprimez-le. Avec `--force`, chaque ligne est écrite et vidée sur le disque
  après la réussite de son renommage ou de sa fusion : un passage arrêté par une erreur ou un signal garde les lignes
  des fusions faites. Une opération échouée ou refusée (doublon protégé depuis
  l'analyse, adresse de la corbeille) n'y figure pas, ni une fusion dans une
  gagnante dont la promotion a échoué (sautée : cette page garde son adresse
  variante). En `--dry-run`, le fichier décrit le plan.
- Les chaînes Wayback-de-Wayback sont résolues transitivement en une seule passe.
- Le bilan compte `renamed`, `promoted`, `merged`, `collision groups` et les
  champs `backfilled`. En `--dry-run`, les cinq lignes `Cascade-deleted`
  comptent ce que les fusions supprimeraient, et une ligne compte les liens des
  pages fusionnées. Le remappage des liens et le
  remplissage ne sont pas simulés : une ligne le dit à la place des quatre
  comptes de liens.

**Runbook de dédoublonnage** (doublons de variantes : http/https, www, slash
final) — pour résorber un corpus existant pollué par des lignes qui sont des
variantes d'une même URL :

```bash
# 1. Sauvegarde (checkpoint du WAL d'abord)
sqlite3 data/mwi.db "PRAGMA wal_checkpoint(TRUNCATE);"
# Sauvegarde compatible WAL. Un simple `cp data/mwi.db` NE suffit PAS : la base
# tourne en mode WAL, les transactions validées vivent donc dans data/mwi.db-wal
# jusqu'à un checkpoint — copier le seul fichier principal peut les perdre.
sqlite3 data/mwi.db ".backup data/mwi.db.bak_$(date +%Y%m%d_%H%M%S)"

# 2. Activer les règles strictes (les fixer aussi dans settings.py pour que les
#    crawls futurs continuent de les appliquer — sinon les variantes réapparaissent)
export MWI_URL_FORCE_HTTPS=true
export MWI_URL_STRIP_WWW=true
# et modifier settings.py : "trailing_slash": "strip"  (pas de surcharge par variable d'environnement)

# 3. Auditer, puis appliquer (tout ou rien, relançable, converge)
uv run python mywi.py land normalize --name=LAND_NAME --dry-run --verbose
uv run python mywi.py land normalize --name=LAND_NAME --expect=EMPREINTE

# 4. Vérifier : un second dry-run signale 0 changement, et
#    SELECT url, COUNT(*) FROM expression WHERE land_id=? GROUP BY url
#    HAVING COUNT(*)>1;  ne renvoie aucune ligne

# 5. Recalculer la pertinence et reconstruire liens/médias depuis les readables fusionnés
uv run python mywi.py land consolidate --name=LAND_NAME
```

Les doublons exacts hérités (plusieurs lignes partageant déjà la même URL
canonique) sont aussi résorbés : la ligne la plus riche survit, ses sœurs y sont
fusionnées. Limites connues : `https://site.com` et `https://site.com/` ne
convergent que sous la politique `strip` (le défaut `preserve` en garde deux nœuds) ;
`--limit` plafonne les groupes de collision, et un groupe n'est jamais coupé (les relances convergent). Sur de très grosses bases,
préférez travailler sur une copie locale (les E/S SQLite sur un disque synchronisé
dans le cloud sont lentes), puis remettez le fichier en place.

**Circuit breaker archive.org** — quand archive.org est injoignable (ce qui
arrive fréquemment depuis 2024), le repli Wayback du pipeline readable ouvre un
breaker valable pour tout le processus après 5 échecs consécutifs et saute le
repli pendant 5 minutes. Économise jusqu'à ~10 s par expression pendant les pannes.

**Travailler sur une autre base que `data/mwi.db`** — chaque commande CLI
accepte un flag global `--db PATH` qui remplace l'emplacement du fichier SQLite.
Utile pour des projets menés en parallèle, des sauvegardes, ou des fichiers reçus
de collaborateurs qui ne s'appellent pas `mwi.db` :

```bash
uv run python mywi.py land normalize --name=foo --db /path/to/projectA.db --dry-run
uv run python mywi.py db migrate --db ./backups/melenchon_v2.db
uv run python mywi.py land export --name=bar --db /tmp/incoming.db --type=pagecsv
```

Un fichier qui porte les tables d'un autre programme (les comptes d'une
interface web, par exemple) est refusé par toute commande, `db setup` compris,
et laissé tel quel : `--db: not a MyWebIntelligence database: <chemin>`, code `1`.
Une base se reconnaît aux colonnes de sa table `land` ou à son historique de
migrations, non au nom de ses tables ; celles que vous y avez ajoutées ne
comptent pas.

Alternative sans modification du code : `MYWI_DATA_DIR=/some/dir uv run python mywi.py …`
(le fichier doit alors s'appeler `mwi.db` dans ce dossier, et `settings.py`
doit lire la variable, comme le font le gabarit et les fichiers écrits par les
assistants).

---

## Tests

MyWI inclut une suite de tests aux standards JOSS. Lancez `make test` : sa dernière ligne
donne les chiffres du jour. Attendez-vous à **2 skips** — les deux tests réseau réels
(curl_cffi, Playwright), ignorés par construction — et à quelques tests
**désélectionnés** : ceux qui exigent une clé d'API (`make test-apis`) ou une instance
SearXNG active (`make test-integration`). Couverture ~87 % à la dernière mesure
(10 juin 2026).

### Démarrage rapide

```bash
# Installer les dépendances de test (uv installe automatiquement le groupe dev — pytest,
# pytest-asyncio, aioresponses, pytest-cov). Repli pip : pip install -r requirements.txt
uv sync

# Tests de base, sans clés API, sans réseau (environ une minute). Les cibles Make appellent `uv run` en interne.
make test

# Idem, avec rapport de couverture (ouvrir htmlcov/index.html)
make test-cov
```

### Structure des tests

La suite est à plat et numérotée, `tests/test_NN_*.py`, un fichier par domaine de
comportement. `make list-tests` affiche chaque test ; les comptes par fichier bougent
trop souvent pour valoir la peine d'être recopiés ici.

| Fichiers | Domaine |
|-------|------|
| `test_01` – `test_08` | Socle : installation et migrations, gestion des lands, crawl et extraction, exports, analyse des médias, embeddings, workflows de bout en bout, stockage du HTML brut (`--fullhtml`) |
| `test_09` | Normalisation des URLs |
| `test_10` – `test_14` | Cascade de récupération (aiohttp → curl_cffi → Playwright → archive.org), `fetch_method`, `--retry-status`, pool de navigateurs partagé |
| `test_16` | Routeur SerpAPI (`land urlist`) |
| `test_17` – `test_25` | Routeur de recherche multi-API : modèles, les cinq fournisseurs, routeur, contrôleur, intégration |
| `test_26` | Lands multilingues |
| `test_27` | Correctifs de la CLI (confirmations, `--http=ERR`, troncature, dry-run) |
| `test_28` – `test_31` | Contexte des liens, réseau de liens du HTML brut, parseur de liens markdown, consolidation des liens |
| `test_32` | Verdicts LLM respectés par `consolidate`, mode controverse |
| `test_33` | Heuristiques de domaine |
| `test_34` – `test_38` | Liens du corps : banc hors ligne, extraction, classification `kind`, export `--link-profile`, pipeline de normalisation |
| `test_39` – `test_50` | Robustesse et reproductibilité : sous-processus Mercury, empreinte perceptuelle, pagination keyset, consolidate atomique, gardes de dry-run, lots du readable, codes de sortie, occurrences de paragraphes, workflow CI, gate LLM asynchrone, déterminisme des exports, liens des README |
| `test_51` | Statistiques du planificateur SQLite et pragmas |
| `test_52` | Codage des liens par quatre juges LLM |
| `test_53` | Rattachement des jumelles d'URL à l'export (`--resolve-twins`) |
| `test_55` | Version unique : déclarations, `--version`, CHANGELOG daté, métadonnées de citation |
| `test_56` | Verrou d'écriture : délai déclaré, erreurs de verrou comptées à part |
| `test_57` | Niveau de schéma : noms de tables déclarés, migrations 001, 013 et 017, historique inscrit par `db setup`, contrôle du niveau avant une commande, garde des cascades |
| `test_58` | Écritures restreintes : une commande n'écrit que les colonnes qu'elle modifie, une modification faite entre-temps par une autre connexion est conservée |
| `test_59` | Contrat de sortie : marqueurs de progression, compte d'export et lignes de résultat que lit MyWebAPI, lignes de résumé |
| `test_60` | Empaquetage, sans Docker : le contexte de build, l'image et les fichiers qui la construisent ou la lancent |
| `test_61` | Scripts de maintenance : ce que supprime `prune_malformed_links.py` et dans quel fichier, la sauvegarde de `sqlite_recover.sh`, les arguments de `crawl_robuste.sh` |
| `test_62` | Schéma 018 : une base migrée depuis 017 et une base neuve concordent, rejeu et reprise, déclencheurs du plein texte et des révisions, cascades, écrivains sans clés étrangères, exclusion des adresses retirées, copie de sauvegarde |
| `test_63` | Pages protégées : un prédicat unique, respecté par le crawl, `land readable`, `land normalize`, `land delete --maxrel` et `--prune-orphans` ; pertinence marquée à jour |
| `test_64` | `db reindex` : un index décalé ou absent est reconstruit avec ses déclencheurs, rejeu sans effet, un contrôle échoué sort en `0` |
| `test_65` | Corbeille : retrait entier ou nul sur l'empreinte de l'aperçu, restauration avec renumérotation et liens en attente, échéance, refus qui gardent l'archive, purge et exclusion |
| `test_66` | `settings show` : une ligne JSON, une clé posée dans l'environnement jamais imprimée, booléens et nombres en chaînes, une adresse sans ses identifiants, un attribut manquant listé absent, l'environnement lu d'abord là où le moteur le lit d'abord, ni contrôle de niveau ni base ouverte |
| `test_67` | Alimentation d'un land : `split_arg` écarte les morceaux vides, `land addterm` sans terme ne recalcule rien, lignes et compteurs de `land addurl` pour les URL créées, présentes et refusées, une URL à virgule gardée entière par `--path`, `land_relevance` par pages d'identifiants malgré le commit d'une autre connexion |
| `test_68` | Provenance des recherches : fournisseurs demandés, heure de lancement, une ligne de provenance par résultat stocké de `search run` et aucune pour un refusé, ses lignes d'identifiant et de refus ; une requête par `land urlist` quel que soit son découpage, avec sa période, son usage, ses rangs et sa provenance, sans fin quand une fenêtre est abandonnée ou la commande interrompue, une URL connue sous sa forme normalisée sautée ; aucun terme ajouté par l'une ou l'autre voie |
| `test_69` | Crawl d'une requête de recherche : les options et leurs refus, la fermeture de ses résultats par les liens enregistrés (chaîne, cycle, plus court chemin, autre land, page commune), la contre-épreuve (le crawl d'une requête ne lit jamais une page propre à une autre), une page déjà lue rattachée sans nouvelle lecture, une exécution jusqu'à la profondeur visée, une page lue au dernier niveau reliée depuis son texte par un crawl plus profond, ses liens gardés quand elle y est relue, les lignes imprimées, `--limit`, `crawl_depth` et `crawled_at` (interruption, UTC), le crawl du corpus qui prolonge une requête crawlée ; une page protégée pendant sa collecte garde liens et médias, une page marquée avant sa première collecte est collectée ; liens vers des adresses retirées comptés |
| `test_70` | Traitements du texte : `land consolidate --ids` (sélection exacte, refus, pertinence et son indicateur de péremption), `--merge` fermé, échecs d'extraction comptés (réponse d'erreur de Mercury comprise), une page marquée avant tout texte extraite et une page protégée avec texte jamais réécrite sous les trois stratégies, la correspondance de `land normalize` écrite après l'opération, les renommages vers la corbeille refusés, la recherche Wayback coupée par `crawl_fallback_archive_org`, textes et positions d'extraits gardés par les trois verbes |
| `test_88` | Adaptateur PostgreSQL : valeurs, erreurs, verrous, traduction du SQL, création d'un corpus, plein texte ; rien sans `MWI_TEST_PG_DSN` |
| `test_89` | `db copy` entre les moteurs : aller-retour de chaque table, valeurs refusées consignées, rien ne reste d'une copie qui échoue, mêmes exports |
| `test_92` | PostgreSQL : les expressions des longues pages donnent les pages de SQLite ; un corpus créé avant les reçoit par `db migrate`, sans relire de page |

Les anciens smoke tests (`test_cli.py`, `test_core.py`, etc.) se trouvent dans `tests/legacy/` et sont conservés à titre de référence ; `make test` les exécute aussi.

### Toutes les cibles Make

| Commande | Rôle |
|---------|---------|
| `make test` (alias `make test-basic`) | Suite par défaut, sans clés API |
| `make test-postgresql` | La suite par défaut sur PostgreSQL : `MWI_TEST_PG_DSN` nomme un serveur où les tests peuvent écrire |
| `make test-quick` | N'exécute que `test_01_installation.py` (smoke test) |
| `make test-all` | Exécute *tous* les tests, y compris ceux qui nécessitent des clés API |
| `make test-cov` / `make test-cov-open` | Rapport de couverture (ouvert dans le navigateur) |
| `make test-apis` | Tests conditionnés par `MWI_SERPAPI_API_KEY`, `MWI_SEORANK_API_KEY`, `MWI_OPENROUTER_API_KEY` |
| `make test-integration` | Tests de bout en bout lents (réseau) |
| `make lint` / `make lint-all` / `make typecheck` | flake8 classe bugs / flake8 complet / mypy — les trois bloquent la CI |
| `make audit` | Comparer le verrou aux avis de sécurité publiés (réseau) |
| `make image` / `make image-check` | Construire l'image du conteneur, puis la contrôler (uid, contenu de `/app`, réglages, CLI, SQLite, Mercury) ; les deux demandent Docker |
| `make test-01` … `make test-05` | Raccourcis par fichier |
| `make check` | `test-quick` + `test-cov` (recommandé pour la CI) |
| `make joss-test` | Rejoue le flux d'évaluation JOSS |
| `make list-tests` / `make list-markers` | Aides à la découverte |
| `make clean` | Supprime `.pytest_cache`, `htmlcov`, `__pycache__` |

### Tests d'API

Les tests qui appellent des API externes sont automatiquement ignorés en l'absence de clés :

```bash
export MWI_SERPAPI_API_KEY="your_key"
export MWI_SEORANK_API_KEY="your_key"
export MWI_OPENROUTER_API_KEY="your_key"
make test-apis
```

### Pour aller plus loin

**`--db PATH`** redirige le fichier SQLite et **rien d'autre** : le fichier doit déjà exister, et les exports ainsi que `lands/<id>/` vont toujours dans `settings.data_location`. Pointer `--db` vers la base d'un autre projet écrit donc les exports de ce projet dans le dossier de données *courant*.

Pour la définition des marqueurs pytest, voir `pytest.ini`. Pour la configuration de la CI, voir `.github/workflows/ci.yml` ; `.github/workflows/security.yml` joue `make audit` et construit l'image chaque semaine et quand le verrou ou le `Dockerfile` change, sans retenir une fusion.

La CI bloque sur trois contrôles : `make lint` (la classe bugs de flake8 : erreurs de
syntaxe, noms non définis, comparaisons impossibles), `make lint-all` (flake8 complet) et
`make typecheck` (mypy). Les trois sont à zéro : un seul message fait échouer le build.
La CI exécute flake8 sous Python 3.12, qui inspecte aussi les champs des f-strings : un
environnement local en 3.11 peut remonter moins de messages. Pour reproduire le verdict
de la CI : `uv run --locked --python 3.12 flake8 mwi/ --count` (ce qui reconstruit le
`.venv` sous Python 3.12).

# Embeddings & pseudolinks (guide utilisateur)

## Objectif
- Construire des vecteurs au niveau du paragraphe (embeddings) à partir des pages, puis relier les paragraphes similaires d'une page à l'autre (« pseudolinks »).
- En option, classer chaque paire avec un modèle NLI (entailment/neutral/contradiction).
- Exporter les liens entre paragraphes, ainsi que des liens agrégés au niveau des pages et des domaines.

Flux type
1) Crawl + extraction du texte lisible
2) Génération des embeddings (vecteurs de paragraphes)
3) Calcul des similarités (cosinus ou ANN+NLI)
4) Export en CSV (paragraphe/page/domaine)

## Pré-requis & installation
- Base de données initialisée et pages dotées d'un texte lisible.
- Installer les dépendances (uv — recommandé) :
  ```bash
  uv sync                # base
  uv sync --extra ml     # + NLI + accélération FAISS
  ```
- Repli pip (sans uv) :
  ```bash
  python3 -m venv .venv && source .venv/bin/activate
  python -m pip install -U pip
  python -m pip install -r requirements.txt          # base
  python -m pip install -r requirements-ml.txt       # + NLI + accélération FAISS
  ```
- Vérification rapide de l'environnement :
  ```bash
  uv run python mywi.py embedding check
  ```


## Modèles
- Multilingue (recommandé) :
  - MoritzLaurer/mDeBERTa-v3-base-xnli-multilingual-nli-2mil7
- Repli léger (anglais) :
  - typeform/distilbert-base-uncased-mnli
- À définir dans `settings.py:nli_model_name` (les deux exemples y sont documentés).
- Ces deux modèles sont chargés à un commit fixe de leur dépôt Hugging Face. Pour un autre, nommez son commit dans
  `settings.py:nli_model_revisions` ; sans lui, son dernier état est chargé et la commande le dit.

## Réglages (référence des clés)
- Embeddings (bi-encodeur) :
  - `embed_provider` : 'fake' | 'http' | 'openai' | 'mistral' | 'gemini' | 'huggingface' | 'ollama'
  - `embed_model_name`, `embed_batch_size`, `embed_min_paragraph_chars`, `embed_max_paragraph_chars`
  - `embed_similarity_method` : 'cosine' | 'cosine_lsh'
  - `embed_similarity_threshold` (pour les méthodes fondées sur le cosinus)
- Rappel ANN et NLI :
  - `similarity_backend` : 'faiss' | 'bruteforce'
  - `similarity_top_k` : nombre de voisins par paragraphe pour le rappel ANN
  - `nli_model_name`, `nli_fallback_model_name`, `nli_model_revisions`
  - `nli_backend_preference` : 'auto' | 'transformers' | 'crossencoder' | 'fallback'
  - `nli_batch_size`, `nli_max_tokens`
  - `nli_torch_num_threads` : threads Torch (définir aussi `OMP_NUM_THREADS` à l'exécution)
  - `nli_progress_every_pairs`, `nli_show_throughput`
- Variables d'environnement CPU (à exporter dans votre shell) :
  - `OMP_NUM_THREADS=N` (threads OpenMP de FAISS/Torch/NumPy)
  - Optionnel : `MKL_NUM_THREADS=N`, `OPENBLAS_NUM_THREADS=N`, `TOKENIZERS_PARALLELISM=false`

## Commandes & paramètres
- Générer les embeddings :
  ```bash
  uv run python mywi.py embedding generate --name=LAND [--limit N] [--maxtexts N]
  ```
  `--limit` borne les pages découpées en paragraphes, pas la dépense : tout paragraphe
  du land sans vecteur est ensuite envoyé. `--maxtexts N` est le budget : N textes
  distincts au plus partent chez le fournisseur, les autres attendent le lancement
  suivant. Un calcul de similarité remplace toutes les paires du land pour sa méthode.
- Calculer les similarités (au choix) :
  - Cosinus (exact) :
    ```bash
    uv run python mywi.py embedding similarity --name=LAND --method=cosine \
      --threshold=0.85 [--minrel R]
    ```
  - Cosinus LSH (approché) :
    ```bash
    uv run python mywi.py embedding similarity --name=LAND --method=cosine_lsh \
      --lshbits=20 --topk=15 --threshold=0.85 [--minrel R] [--maxpairs M]
    ```
  - ANN + NLI :
    ```bash
    uv run python mywi.py embedding similarity --name=LAND --method=nli \
      --backend=faiss|bruteforce --topk=10 [--minrel R] [--maxpairs M]
    ```
- Exporter les CSV :
  - Paires de paragraphes :
    ```bash
    uv run python mywi.py land export --name=LAND --type=pseudolinks
    ```
  - Agrégation au niveau des pages :
    ```bash
    uv run python mywi.py land export --name=LAND --type=pseudolinkspage
    ```
  - Agrégation au niveau des domaines :
    ```bash
    uv run python mywi.py land export --name=LAND --type=pseudolinksdomain
    ```
- Utilitaires :
  - Vérifier l'environnement : `uv run python mywi.py embedding check`
  - Réinitialiser les embeddings d'un land : `uv run python mywi.py embedding reset --name=LAND` (demande une confirmation `Y` ; `--force` la contourne)

## Dépannage & précautions
- « no NLI model » → sans modèle, la méthode `nli` n'écrit rien et garde les relations d'avant ; installer les extras ML ou passer au modèle EN sûr. Des relations toutes à `score=0`, `score_raw=0.5` viennent d'une version antérieure, qui écrivait alors chaque paire comme neutre : les recalculer.
- « vectors of several models » → le modèle de vecteurs a changé entre deux `embedding generate` : lancer `embedding reset`, puis `embedding generate`.
- « a vector of the answer … » → la réponse du fournisseur ne peut pas être gardée et est refusée en entier : booléen ou autre valeur qui n'est pas un nombre, nombre hors de ce que PostgreSQL range (32 bits), plus de 16 000 nombres, ou autre longueur que le dernier vecteur gardé pour ce modèle. Dans ce dernier cas, si le modèle a bien changé sous le même nom, lancer `embedding reset` sur chaque land qui garde ses anciens vecteurs, puis `embedding generate`.
- « no vector received, N passage(s) without one » → des passages attendent et le fournisseur n'en a rendu aucun : code de sortie `1`. Vérifier le fournisseur et le modèle, puis relancer `embedding generate`.
- « N vector(s) unreadable / empty or of zeros / of another length than L, left out » → `embedding similarity` compare les autres ; `embedding reset`, puis `embedding generate`, les redemande.
- « Pas de colonne `score_raw` » → lancer une fois `uv run python mywi.py db migrate`.
- Segfaults sous macOS (OpenMP/Torch) : venv pip-only ; essayer `OMP_NUM_THREADS=1`, puis augmenter ; en option `KMP_DUPLICATE_LIB_OK=TRUE`.
- Calcul des scores trop lent : diminuer `nli_batch_size`, augmenter modérément les threads, filtrer avec `--minrel`, plafonner avec `--maxpairs`.
- Trop de paires : relever `threshold`, augmenter `lshbits`, réduire `topk`, ou utiliser `--minrel`.
- « database is locked » → un autre processus écrit dans le même fichier SQLite. Une écriture l'attend jusqu'à 5 secondes (`busy_timeout`, réglé dans `mwi/model.py`), puis échoue. `land crawl`, `land readable`, `land consolidate` et `land normalize` poursuivent avec le reste du land, affichent `Lock errors (database is locked): N` après leur résumé et sortent en code `1`. Tant que l'autre processus tient le verrou, chaque écriture de la commande attend le délai entier et la commande continue : une commande qui finit sur des erreurs de verrou dure d'autant plus que le land est grand. Le rafraîchissement des statistiques qui clôt chaque commande n'attend pas le verrou : il imprime aussitôt `PRAGMA optimize skipped (database is locked)`, et la commande suivante les rafraîchit. Attendre la fin de l'autre écriture, puis relancer la commande. Un cas n'est pas réparé par une relance de `land crawl` : quand le verrou a été rencontré pendant l'écriture des lignes média d'une page, cette page est comptée traitée, et non en erreur ; elle garde son texte lisible, sa pertinence et ses liens, il lui manque ces lignes média, et le `land crawl` suivant la saute comme déjà récupérée. `land consolidate --name=LAND` réécrit les lignes média que son texte lisible référence. Une page qu'une version antérieure a enregistrée sans son texte dans ce cas reste sautée : `land crawl --name=LAND --http=200` lui rend son texte, à un prix : la commande récupère à nouveau toutes les pages du land enregistrées avec le statut 200 et remplace leur texte lisible, sauf sur les pages protégées (codées, corrigées, à revoir ou attribuées), qu'elle saute depuis la migration 018. Sauvegarder la base avant.

## Bonnes pratiques — performance

Repères rapides pour arbitrer entre vitesse et qualité :

- Taille petite/moyenne (≤ ~50k paragraphes)
  - Méthode simple et rapide : `cosine` avec `--threshold=0.85` et `--minrel=1`.
  - Exemple :
    ```bash
    uv run python mywi.py embedding similarity --name=LAND --method=cosine \
      --threshold=0.85 --minrel=1
    ```

- Grande taille (≥ ~100k paragraphes)
  - Préférer `cosine_lsh` (approché) et borner l'éventail des voisins (fan-out) ainsi que la sortie :
    - `--lshbits=18–22` (20 par défaut)
    - `--topk=10–20`
    - `--threshold=0.85–0.90`
    - `--minrel=1–2`
    - `--maxpairs` pour plafonner le nombre total de paires (par ex. 5–10M)
  - Exemple :
    ```bash
    uv run python mywi.py embedding similarity --name=LAND --method=cosine_lsh \
      --lshbits=20 --topk=15 --threshold=0.88 --minrel=1 --maxpairs=8000000
    ```

- NLI (ANN + cross-encoder)
  - Utiliser FAISS pour le rappel s'il est disponible : `--backend=faiss`.
  - Commencer petit : `--topk=6–10`, `--minrel=1–2`, `--maxpairs=20k–200k`.
  - Choisir le modèle :
    - Smoke test / passage rapide sur CPU : DistilBERT MNLI (EN) → `typeform/distilbert-base-uncased-mnli`.
    - Qualité multilingue : DeBERTa XNLI → `MoritzLaurer/mDeBERTa-v3-base-xnli-multilingual-nli-2mil7` (nécessite `sentencepiece`).
  - Régler :
    - `nli_batch_size=32–96` selon la RAM.
    - `nli_max_tokens=384–512` si vous voulez tronquer un peu plus pour gagner en vitesse.
  - Exemple :
    ```bash
    uv run python mywi.py embedding similarity --name=LAND --method=nli \
      --backend=faiss --topk=8 --minrel=2 --maxpairs=20000
    ```

- CPU & threads (dans votre venv)
  - Définir les threads : `export OMP_NUM_THREADS=N` (FAISS/Torch/NumPy),
    et `settings.py:nli_torch_num_threads = N` (intra-op Torch).
  - Règle empirique : N = (cœurs disponibles − 1) pour garder de la marge au système.
  - Garder `TOKENIZERS_PARALLELISM=false` pour éviter un surcoût inutile.

- Débit & logs
  - Suivre la progression toutes les `nli_progress_every_pairs` paires, avec le débit (paires/s) et l'ETA.
  - Si le débit est faible, diminuer `nli_max_tokens` ou `nli_batch_size`, et/ou relever `--minrel`.

## Choix du modèle et replis

- Le modèle NLI par défaut peut être multilingue (basé sur DeBERTa) et nécessiter `sentencepiece`.
- Alternative sûre (anglais) : `typeform/distilbert-base-uncased-mnli`.
- À configurer dans `settings.py:nli_model_name`.
- Si aucun modèle ne se charge, la commande sort avec le code `1` et n'écrit aucune relation.

## Progression & logs

- Le rappel journalise toutes les quelques centaines de paragraphes (nombre de paires candidates).
- Le calcul des scores NLI journalise la progression toutes les `settings.nli_progress_every_pairs` paires, avec le débit et l'ETA.
- Le résumé final affiche le nombre total de paires, le temps écoulé et les paires/s.

## Méthodes de similarité

Choisissez une méthode avec `--method` lorsque vous lancez `embedding similarity` :

- `cosine` : cosinus exact paire par paire (O(n²)) sur les embeddings.
  - Adapté aux ensembles petits/moyens. Utilise `--threshold` et, en option, `--minrel`.
  - N'utilise pas FAISS.
- `cosine_lsh` : approché, répartition en buckets par hyperplans LSH + force brute locale.
  - Passe bien à l'échelle sans bibliothèque externe. Utilise `--lshbits`, `--topk`, `--threshold`, `--minrel`, `--maxpairs`.
  - N'utilise pas FAISS.
- `nli` (alias : `ann+nli`, `semantic`) : ANN + cross-encoder NLI, en deux étapes.
  - Étape 1 (rappel) : top-k ANN par paragraphe, via FAISS s'il est disponible, sinon en force brute.
  - Étape 2 (précision) : le cross-encoder NLI renvoie RelationScore ∈ {-1, 0, 1} et ConfidenceScore.
  - Utilise `--backend`, `--topk`, `--minrel`, `--maxpairs`. Voir plus bas pour FAISS.

## Choisir le backend ANN (FAISS)

- Installer FAISS (optionnel) : `uv sync --extra ml` (repli pip : `python -m pip install -r requirements-ml.txt`).
- Surcharge en CLI : `--backend=faiss` pour forcer le rappel FAISS avec `--method=nli`.
- Défaut dans les réglages : `similarity_backend = 'faiss'` pour préférer FAISS quand aucun `--backend` n'est précisé.
- Repli : si FAISS n'est pas installé ou si son import échoue, le rappel utilise automatiquement `bruteforce`.
- Vérifier : `uv run python mywi.py embedding check` affiche `FAISS: available` quand il est détecté.

## Similarité à grande échelle (lands volumineux)

Pour les grandes collections (de centaines de milliers à des millions de paragraphes), préférez la méthode fondée sur LSH et contraignez la recherche et la sortie :

```bash
# Buckets LSH + top-k par paragraphe + plafond strict du nombre total de paires
uv run python mywi.py embedding similarity \
  --name=MyResearchTopic \
  --method=cosine_lsh \
  --threshold=0.85 \
  --lshbits=20 \
  --topk=15 \
  --minrel=1 \
  --maxpairs=5000000
```

- `--method=cosine_lsh` : recherche approchée par hyperplans aléatoires ; réduit drastiquement le nombre de paires candidates.
- `--lshbits` : nombre d'hyperplans/bits (plus élevé → buckets plus fins, par ex. 18–22).
- `--topk` : ne garder que les K meilleurs voisins par paragraphe (limite l'éventail des voisins par source).
- `--threshold` : seuil de cosinus ; le relever réduit le nombre de paires.
- `--minrel` : filtre les paragraphes selon la pertinence de l'expression (écarte le contenu de faible valeur).
- `--maxpairs` : plafond strict du nombre de paires écrites en base. Les meilleures sont gardées (paragraphes identiques, puis scores les plus hauts pour `cosine_lsh`, paires les plus proches pour `nli`), en mémoire jusqu'à la fin du traitement.

Suggestions de réglage :
- Commencer avec `--lshbits=20`, `--topk=10–20`, `--threshold=0.85`, `--minrel=1`.
- S'il y a trop de paires, augmenter `lshbits`, relever `threshold` ou réduire `topk`.

## Relations NLI (ANN + cross-encoder)

Classer les relations logiques entre paragraphes (entailment/paraphrase = 1, neutral = 0, contradiction = -1) au moyen d'un pipeline en deux étapes : rappel ANN, puis cross-encoder NLI.

Pré-requis (optionnels, à installer seulement si vous avez besoin de NLI ou d'un rappel ANN plus rapide) :
```bash
uv sync --extra ml   # Cross-encoder NLI (sentence-transformers, transformers) + FAISS pour un rappel ANN plus rapide
# Repli pip : python -m pip install -r requirements-ml.txt
```

Exemple de commande :
```bash
# --backend : bruteforce, ou faiss s'il est installé · --topk : candidats par paragraphe issus du rappel ANN
# --minrel : filtre de pertinence optionnel · --maxpairs : plafond de sécurité optionnel
uv run python mywi.py embedding similarity --name=MyResearchTopic --method=nli --backend=bruteforce --topk=50 --minrel=1 --maxpairs=2000000
```

Réglages concernés :
- `nli_model_name` (par défaut : MoritzLaurer/mDeBERTa-v3-base-xnli-multilingual-nli-2mil7)
- `nli_batch_size` (par défaut : 64)
- `similarity_backend` ('bruteforce' | 'faiss')
- `similarity_top_k` (par défaut : 50)

Recettes rapides :
- Cosinus exact (petit ensemble) :
  ```bash
  uv run python mywi.py embedding similarity --name=MyResearchTopic --method=cosine --threshold=0.85 --minrel=1
  ```
- Cosinus approché (grand ensemble, sans dépendances) :
  ```bash
  uv run python mywi.py embedding similarity --name=MyResearchTopic --method=cosine_lsh --lshbits=20 --topk=15 --threshold=0.85 --minrel=1 --maxpairs=5000000
  ```
- ANN + NLI avec FAISS :
  ```bash
  uv sync --extra ml
  uv run python mywi.py embedding similarity --name=MyResearchTopic --method=nli --backend=faiss --topk=50 --minrel=1 --maxpairs=2000000
  ```

Export CSV (pseudolinks) :
- `uv run python mywi.py land export --name=MyResearchTopic --type=pseudolinks`
- Colonnes : `Source_ParagraphID, Target_ParagraphID, RelationScore, ConfidenceScore, Source_Text, Target_Text, Source_ExpressionID, Target_ExpressionID`

Vérification rapide de l'environnement :
```bash
uv run python mywi.py embedding check
```

Affiche la configuration du fournisseur, les bibliothèques optionnelles (faiss/sentence-transformers/transformers) et la disponibilité des tables de la base.

# Dépannage & réparation

## Garder le schéma de base à jour

Lorsque vous récupérez une version plus récente de MyWI, amenez votre base existante au niveau de schéma du code.

```bash
uv run python mywi.py db migrate
```

Cette commande est idempotente : elle applique les migrations que l'historique de `data/mwi.db` (ou de l'emplacement indiqué par `MYWI_DATA_DIR`) ne porte pas encore, puis ajoute quelques colonnes si elles manquent toujours. Lancez-la après chaque mise à jour ou avant de partager une base. `db setup` inscrit toutes les migrations comme appliquées : une base qu'il vient de créer n'a rien à migrer. Quand un outil qui ouvre le fichier sans clés étrangères (mwiR, le shell sqlite3) a supprimé des pages ou des lands, les lignes de la migration 018 qui les visaient restent : `db migrate` les compte dans un avertissement, `[migrate] Warning: rows of migration 018 point at a deleted page, land or query (...)`, et réussit quand même.

Toute autre commande contrôle ce niveau avant d'ouvrir la base (sauf `db setup`, `db migrate`, `search check` et `settings show`). Sur une base en retard, elle imprime une ligne et sort en code `1` sans s'exécuter :

```text
[schema] /chemin/vers/mwi.db is behind this code: 3 migration(s) pending, first 015_paragraph_occurrences. Back up the file, then run "db migrate" on it.
```

Un fichier sans table `land` (fichier vide, base que `db setup` n'a jamais construite) est renvoyé vers `db setup`. Une commande refusée laisse le fichier tel quel : il n'est pas créé, une base en journal de reprise (`delete`) ne passe pas en WAL, et aucun fichier `-wal` ni `-shm` n'apparaît à côté d'une base WAL fermée proprement. Un fichier que SQLite ne peut pas lire est refusé de la même façon, sur la ligne `[schema] <chemin>: cannot read the schema level (<erreur>)`. Une base en journal de reprise laissée avec son fichier `-journal` par une transaction interrompue est refusée sur une ligne qui le dit : sauvegarder les deux fichiers, puis ouvrir la base une fois avec le shell `sqlite3`, qui annule la transaction. Sans `migrations/migrate.py`, toute commande soumise au contrôle imprime `[schema] Error: unable to locate migration manager module` et sort en code `1`. Il n'y a pas de contournement : pour lire une base que vous gardez à un niveau antérieur, utilisez la révision qui l'a produite. Une base migrée par une révision plus récente donne un avertissement et la commande s'exécute.

Par précaution, sauvegardez le fichier avant de migrer :

```bash
# Sauvegarde compatible WAL. Un simple `cp data/mwi.db` ne suffit PAS : la base
# tourne en mode WAL, donc les transactions validées vivent dans data/mwi.db-wal
# jusqu'à un checkpoint — copier le seul fichier principal peut les perdre.
sqlite3 data/mwi.db ".backup data/mwi.db.bak_$(date +%Y%m%d_%H%M%S)"
```

## Réparer l'attribution des domaines archive.org

D'anciens crawls ont parfois rattaché `archive.org` (ou `web.archive.org`) comme `domain` d'une `Expression` alors que le contenu réel provenait d'un autre hôte (repli sur la Wayback Machine). Lancez la commande de maintenance ci-dessous pour réattribuer ces expressions au bon domaine, en réanalysant l'URL archivée :

```bash
# Aperçu seulement — liste les expressions concernées, n'écrit rien
uv run python mywi.py db fix_archive_domains --dry-run

# Appliquer la réattribution
uv run python mywi.py db fix_archive_domains
```

La commande est non destructive — elle se contente de mettre à jour la clé étrangère `expression.domain` et de créer les lignes `Domain` manquantes. Utilisez d'abord `--dry-run` pour examiner ce qui changerait (rien n'est écrit, et aucune ligne `Domain` n'est créée). Lancez-la après un `db migrate` si vous soupçonnez qu'archive.org est surreprésenté dans vos statistiques de domaines.

## Reconstruire l'index plein texte

L'index plein texte des pages (`expression_fts`, migration 018) suit `expression` par ses déclencheurs. Une copie qui l'a perdu, ou un écrivain qui a contourné les déclencheurs, le laisse absent ou décalé : MyWebAPI répond alors à ses recherches par 503 `search_unavailable`. Pour le reconstruire :

```bash
uv run python mywi.py db reindex
```

Le verbe recrée la table et ses déclencheurs s'ils manquent, reconstruit l'index à partir du titre, du chapeau et du texte de chaque page, le contrôle contre les pages et affiche leur nombre ; il sort en `0` si le contrôle échoue. Le rejouer ne change rien. Il lit toutes les pages : environ une minute pour 100 000 pages, comme la migration.

## Retirer, restaurer et purger des pages

La migration 018 donne une corbeille à chaque corpus. Un retrait archive les pages avec ce qui en dépend, puis les supprime ; leur adresse ne revient ni par la collecte, ni par une recherche, ni par un import, ni par un lien, pas plus qu'une variante que `url_normalization` ramène à la même forme. D'abord l'aperçu (MyWebAPI le fait par `POST /lands/{name}/remove/preview`), puis le retrait sur l'empreinte de l'aperçu :

```bash
uv run python mywi.py land remove --name MyLand --ids 3,8 --expect 0123456789abcdef
uv run python mywi.py land restore --name MyLand --ids 7
uv run python mywi.py land purge --name MyLand
```

Un retrait se fait en entier ou pas du tout ; il est refusé si une page a changé depuis l'aperçu, ou si la base n'a pas les cascades de la migration 018. Une restauration reprend les entrées une à une et rend extraits, paragraphes, médias, état, provenance et liens ; une entrée est refusée, son archive gardée, après la rétention (`trash_retention_days`, 30 jours), si son adresse est revenue (y compris, depuis le retrait, sous la forme que lui donne `url_normalization`), ou si une étiquette de ses extraits a disparu ou changé de nom. `land purge` vide les archives échues (avec `--ids`, celles qui sont nommées, aussitôt) ; l'adresse reste exclue.

## Afficher les réglages effectifs

| Commande | Description |
|----------|-------------|
| `uv run python mywi.py settings show` | Une ligne JSON, `{"values": {...}, "secrets": {...}, "absent": [...]}`, pour une liste fixe de réglages nommés par leur variable d'environnement : la valeur lue par `settings.py` pour un réglage non secret (`true`/`false`, un nombre en texte, une adresse sans son `user:password@` ni la valeur de ses paramètres sensibles), seulement `true`/`false` pour une clé d'API, et les noms dont `settings.py` ne définit pas l'attribut ; les noms que le moteur lit d'abord dans l'environnement (`SEARXNG_BASE_URL` et les clés des fournisseurs de recherche) y sont lus d'abord ici aussi |

MyWebAPI la lance avec l'environnement qu'un travail recevrait, pour savoir si un réglage atteint le moteur. Le verbe n'imprime aucune clé, ni aucune partie d'une clé ; il n'ouvre pas de base, ne fait aucun appel réseau et, comme `search check`, échappe au contrôle du niveau de schéma.

## Corpus PostgreSQL

Un corpus vit dans un fichier SQLite, qui ne demande rien d'autre, ou dans un
serveur PostgreSQL, qui laisse plusieurs personnes écrire en même temps et porte
des corpus de millions de pages. Chaque commande fait le même travail sur les
deux et rend le même résultat ; le choix se fait corpus par corpus.

Un corpus PostgreSQL est un schéma d'une base. Un petit fichier le représente,
sous l'extension `.mwipg`, et `--db` le prend comme un fichier SQLite :

```json
{"format": 1, "engine": "postgresql", "server": "labo", "schema": "gilets_jaunes"}
```

L'adresse et le mot de passe du serveur n'y sont jamais. Ils sont dans un fichier
à vous, lisible par vous seul (`chmod 600`), que nomme `MWI_PG_SERVERS_FILE` :

```json
{"format": 1, "servers": {"labo": {"host": "db.example.org", "port": 5432, "dbname": "mwi", "user": "mwi", "password": "..."}}}
```

Les clés d'un serveur sont `host`, `port`, `dbname`, `user`, `password`,
`sslmode` et `sslrootcert` ; toute autre est refusée.

```bash
export MWI_PG_SERVERS_FILE=/chemin/vers/postgres_servers.json
uv run python mywi.py db setup --db data/gilets_jaunes.mwipg     # crée le schéma
uv run python mywi.py land list --db data/gilets_jaunes.mwipg
```

- **Serveur** : PostgreSQL 17 ou plus récent, encodage UTF8. Le compte doit avoir
  le droit de créer un schéma dans la base. L'image essayée est
  `pgvector/pgvector:0.8.7-pg18-trixie`.
- **Écrire en même temps** : une commande qui lit, décide et écrit prend un verrou
  sur son corpus, comme sur SQLite ; une écriture attend 5 secondes au plus, puis
  affiche le même `database is locked`. La lecture n'attend jamais. Deux corpus
  d'un serveur ne s'attendent pas.
- **Texte** : PostgreSQL garde de l'UTF-8 valide, sans le caractère NUL. Une page
  qui en porte un est enregistrée avec `U+FFFD` à sa place, et une ligne le dit.
- **Recherche** : les mots en alphabet latin sont coupés et ramenés sans accent
  comme sur SQLite ; le grec et le cyrillique perdent ici plus d'accents, et une
  recherche trouve un peu plus. Une expression est trouvée où qu'elle soit :
  quand l'index ne peut pas le dire, dans une longue page, son texte est lu, ce
  qui prend plus de temps. Un mot de plus de 2 047 octets n'est pas indexé :
  les mots qui l'entourent peuvent passer pour une expression. Une page de plus
  d'un million d'octets de mots distincts n'est trouvable que par son début, et
  une ligne dit combien.
- **Déplacer un corpus** : `db copy` crée un corpus neuf sur l'autre moteur, dans un
  sens comme dans l'autre, et laisse le premier tel quel :

  ```bash
  uv run python mywi.py db copy --db data/gilets_jaunes.db --to data/gilets_jaunes.mwipg
  uv run python mywi.py db copy --db data/gilets_jaunes.mwipg --to data/gilets_jaunes_2.db
  ```

  La cible ne doit pas exister (un schéma : ne porter aucune table). Elle est relue
  et comparée à la source, valeur par valeur, avant d'être gardée. Une copie
  interrompue ne laisse rien, sauf un programme tué net (`kill -9`, coupure de
  courant) : il peut laisser un fichier caché `.partial` et un
  `<cible>.rejects.csv`, à supprimer avant l'essai suivant. Si le serveur se tait à
  la toute dernière étape, la copie dit que personne ne peut savoir si elle est là :
  regarder la cible avant de recommencer. Ce que la cible ne rend pas tel quel va,
  avec sa valeur d'origine, dans `<cible>.rejects.csv` (`--report` nomme un autre
  fichier) : un texte qui porte un caractère NUL ou de l'UTF-8 invalide, une colonne
  de nombres qui contient des mots, une date où SQLite lit un nombre (`2020.10`),
  une ligne dont la page a disparu. Une table ou une colonne étrangère au programme
  y est nommée avec son nombre de lignes ; ses valeurs restent dans la source. Les
  vues, index et déclencheurs ajoutés à la main ne sont pas copiés. Deux gigaoctets ont pris
  quatre minutes dans un sens et deux dans l'autre, sur un portable.
- **Sauvegarde** : `pg_dump --schema=gilets_jaunes` sur le serveur, ou `db copy` vers un fichier. La copie du seul
  fichier `.mwipg` ne sauve rien. `scripts/sqlite_recover.sh` et les commandes
  `sqlite3` de cette page valent pour les fichiers SQLite.

## Récupération SQLite

Si votre base SQLite est corrompue (par ex. « database disk image is malformed »), vous pouvez tenter une récupération non destructive avec le script utilitaire fourni. Il sauvegarde la base d'origine, essaie `sqlite3 .recover` (puis `.dump` en repli), reconstruit une nouvelle base et vérifie son intégrité.

Prérequis :
- `sqlite3` disponible dans votre shell.

Étapes :
```bash
chmod +x scripts/sqlite_recover.sh
# Utilisation : scripts/sqlite_recover.sh [INPUT_DB] [OUTPUT_DB]
scripts/sqlite_recover.sh data/mwi.db data/mwi_repaired.db
```

Ce que fait le script :
- Sauvegarde `data/mwi.db` par SQLite (`.backup` : un seul fichier cohérent, WAL compris) dans `data/sqlite_repair_<timestamp>/backup/` ; si SQLite ne peut pas le lire, copie le fichier et ses `-wal` / `-shm` tels quels, et le signale
- Force un point de contrôle du WAL sur `data/mwi.db` lui-même : à lancer sans autre écrivain sur la base
- Tente d'abord `.recover`, se replie sur `.dump` dans `data/sqlite_repair_<timestamp>/dump/`
- Reconstruit `data/mwi_repaired.db`, exécute `PRAGMA integrity_check;` et liste les tables sous `data/sqlite_repair_<timestamp>/logs/`

Validez la base réparée avec MyWI sans remplacer l'originale :
```bash
mkdir -p data/test-repaired
cp data/mwi_repaired.db data/test-repaired/mwi.db
MYWI_DATA_DIR="$PWD/data/test-repaired" uv run python mywi.py land list
```

Si tout semble correct, adoptez la base réparée (après une sauvegarde manuelle) :
```bash
# Sauvegarde compatible WAL. Un simple `cp data/mwi.db` ne suffit PAS : la base
# tourne en mode WAL, donc les transactions validées vivent dans data/mwi.db-wal
# jusqu'à un checkpoint — copier le seul fichier principal peut les perdre.
sqlite3 data/mwi.db ".backup data/mwi.db.bak_$(date +%Y%m%d_%H%M%S)"
mv data/mwi_repaired.db data/mwi.db
```

Remarque : vous pouvez faire pointer temporairement l'application vers un autre répertoire de données grâce à la variable d'environnement `MYWI_DATA_DIR` ; elle remplace `settings.py:data_location` pour cette session si `settings.py` la lit, comme le font le gabarit et tout fichier écrit par les assistants. Un `settings.py` qui donne à `data_location` un chemin écrit en clair ignore la variable.

# Pour les développeurs

## Architecture & fonctionnement interne

### Structure des fichiers & flux

```
mywi.py  →  mwi/cli.py  →  mwi/controller.py  →  mwi/core.py & mwi/export.py
                                     ↘︎ mwi/model.py (Peewee ORM)
                                     ↘︎ mwi/embedding_pipeline.py (paragraph embeddings)
```

- **mywi.py** : point d'entrée console, lance la CLI.
- **mwi/cli.py** : analyse les arguments de la CLI, distribue les commandes aux contrôleurs.
- **mwi/controller.py** : associe les verbes à la logique métier de core/export/model.
- **mwi/core.py** : algorithmes principaux (crawl, parsing, pipelines, calcul des scores, etc.).
- **mwi/export.py** : exporteurs (CSV, GEXF, corpus).
- **mwi/model.py** : schéma de la base de données (ORM Peewee).

### Schéma de données (via Peewee)

- **Land** : projet ou sujet de recherche. Colonne notable : `fullhtml` (INTEGER, défaut `0`) — quand elle vaut `1` (via `land create --fullhtml=TRUE`), les crawls de ce Land stockent par défaut le HTML brut de chaque page dans `Expression.html`.
- **Word** : vocabulaire normalisé.
- **LandDictionary** : relation plusieurs-à-plusieurs Land/Word.
- **Domain** : site web / domaine unique.
- **Expression** : URL / page individuelle. Colonnes supplémentaires ajoutées par des migrations récentes :
  - `html` (TEXT, nullable) — HTML brut conservé quand `--fullhtml=TRUE` est en vigueur (migration `007`).
  - `seorank` (TEXT, nullable) — charge utile JSON brute de l'API SEO Rank (migration `006`).
  - `validllm` (`oui`/`non`/null) et `validmodel` (slug du modèle OpenRouter) — verdict LLM en masse (migration `005`).
- **ExpressionLink** : lien orienté entre Expressions.
- **Media** : images, vidéos, audio contenus dans les Expressions.
- **Paragraph / ParagraphEmbedding / ParagraphSimilarity** : stockage des paragraphes, embeddings et liens sémantiques (pseudolinks).
- **Tag** : tags hiérarchiques.
- **TaggedContent** : extraits tagués dans les Expressions.

### Workflows principaux

- **Initialisation du projet** : `uv run python mywi.py db setup`
- **Analyse des médias** : `uv run python mywi.py land medianalyse --name=LAND_NAME [--depth=DEPTH] [--minrel=MIN_RELEVANCE]`
- **Cycle de vie d'un Land** : créer, ajouter des termes, ajouter des URL, crawler, extraire le contenu lisible, exporter, nettoyer/supprimer.
- **Enrichissement SEO Rank** : `uv run python mywi.py land seorank --name=LAND [--limit N] [--depth D] [--force]`
- **Traitement des domaines** : `uv run python mywi.py domain crawl`
- **Export des tags** : `uv run python mywi.py tag export`
- **Mise à jour des heuristiques** : `uv run python mywi.py heuristic update [--land=X] [--html] [--fetch-missing --limit=N]`
- **Embeddings & similarité** :
  - Génération : `uv run python mywi.py embedding generate --name=LAND [--limit N] [--maxtexts N]`
  - Similarité : `uv run python mywi.py embedding similarity --name=LAND [--threshold 0.85] [--method cosine]`

### Notes d'implémentation

- **Score de pertinence** : somme pondérée des occurrences de lemmes dans le titre / le contenu ; chaque lemme distinct compte une fois, quel que soit le nombre de langues ou de casses d'un terme qui le partagent.
- **Lots asynchrones** : concurrence polie pour le crawl.
- **Extraction des médias** : les URL d'images (`.jpg`, `.jpeg`, `.png`, `.gif`, `.webp`, `.bmp`, `.svg`, quelle que soit la casse), de vidéos et de sons sont enregistrées dans `Media` ; leur mesure (dimensions, EXIF, empreintes, couleurs) est une étape distincte, `land medianalyse`.
- **Export** : formats multiples, SQL dynamique, GEXF avec attributs.
- **Adresses imprimées** (`mwi/redaction.py`) : les lignes et les erreurs imprimées montrent `***` à la place des identifiants d'une adresse, de la valeur de ses paramètres sensibles (`token`, `key`, `password`, `signature`, etc.) et des clés et jetons de `settings.py` et de l'environnement. Les autres paramètres (`utm_source`, `fbclid`, etc.) restent visibles. La base, les exports et les fichiers de `--report` gardent chaque adresse entière.

### Réglages

Variables clés de `settings.py` :
- `data_location`, `user_agent`, `parallel_connections`, `default_timeout`, `archive`, `heuristics`.

#### Configuration des embeddings
- `embed_provider` : 'fake' (local, déterministe) ou 'http'
- Fournisseurs pris en charge : `fake`, `http`, `openai`, `mistral`, `gemini`, `huggingface`, `ollama`
- `embed_api_url` : URL du fournisseur HTTP générique (POST {"model": name, "input": [texts...]})
- `embed_model_name` : libellé du modèle stocké avec les vecteurs
- `embed_batch_size` : taille des lots lors des appels au fournisseur
- `embed_min_paragraph_chars` / `embed_max_paragraph_chars` : bornes de longueur des paragraphes
- `embed_similarity_threshold` / `embed_similarity_method` : seuil de filtrage et méthode de similarité
  
Clés propres à chaque fournisseur :
- OpenAI : `embed_openai_base_url` (défaut `https://api.openai.com/v1`), `embed_openai_api_key`
- Mistral : `embed_mistral_base_url` (défaut `https://api.mistral.ai/v1`), `embed_mistral_api_key`
- Gemini : `embed_gemini_base_url` (défaut `https://generativelanguage.googleapis.com/v1beta`), `embed_gemini_api_key` (envoyée dans l'en-tête `x-goog-api-key`)
- Hugging Face : `embed_hf_base_url` (défaut `https://api-inference.huggingface.co/models`), `embed_hf_api_key`
- Ollama : `embed_ollama_base_url` (défaut `http://localhost:11434`)
  
Remarques :
- OpenAI/Mistral attendent la charge utile `{ "model": name, "input": [texts...] }` et renvoient `{ "data": [{"embedding": [...]}, ...] }`.
- Gemini utilise `:batchEmbedContents` et renvoie `{ "embeddings": [{"values": [...]}, ...] }`.
- Hugging Face accepte `{ "inputs": [texts...] }` et renvoie généralement une liste de vecteurs.
- Ollama (local) ne traite pas par lots : appels séquentiels à `/api/embeddings` avec `{ "model": name, "prompt": text }`.

#### Optionnel : gate de pertinence OpenRouter (filtre IA oui/non)

Si elle est activée, les pages sont d'abord jugées par un LLM (via OpenRouter) comme pertinentes (oui) ou non (non). Un « non » fixe `relevance=0` et interrompt la suite du traitement ; sinon, la pertinence pondérée classique est calculée. `land crawl`, `land readable --llm=true`, `land consolidate --llm=true` et `land llm validate` enregistrent la réponse dans `validllm` (`oui` ou `non`) et le modèle dans `validmodel` ; une réponse illisible, ou une gate qui n'a pas tourné, laisse le verdict stocké tel quel. Un `validllm='non'` stocké maintient la page à `relevance=0` à travers chaque recalcul ultérieur, gate activée ou non, jusqu'à ce qu'un passage ultérieur de la gate réponde `oui` : `land crawl`, `land readable`, `land consolidate`, `land addterm` et `land relemm`. Le garde de langue tient de la même façon : une page dont la langue détectée est hors des langues du land obtient `0` dans chacun d'eux, et `land crawl`, `land readable --llm=true`, `land consolidate --llm=true` et `land llm validate` ne l'envoient pas au LLM. Une page sans langue détectée n'est pas rejetée.

Une erreur de la gate se replie sur la pertinence pondérée. Une erreur de la
pertinence pondérée elle-même (le tokeniseur ou la racinisation qui lèvent)
n'est pas une pertinence de `0` : `land crawl` et `land readable` comptent la
page en erreur et ne l'enregistrent pas, la passe suivante la retente ;
`land consolidate` la compte en erreur et laisse l'expression telle qu'elle
était ; `land addterm` et `land relemm` gardent son score stocké et finissent
sur `Relevance: <n> expressions updated, <e> kept on a scoring error`.

Les prompts sont **en anglais partout** et énoncent explicitement la langue de
travail du projet (par ex. *« The project's working language is French (fr) »*),
en demandant au modèle de raisonner dans le contexte culturel et linguistique du
projet. Le parseur oui/non accepte à la fois `oui`/`non` et `yes`/`no`.

**Mode analyse de controverse (issue mode)** — quand il est actif, la gate ne
retient que les pages éditoriales / de prise de position qui engagent la
problématique du projet (une position, un argument, une opinion, une analyse ou
une information substantielle) et rejette les pages d'index / de sommaire / de
navigation ainsi que les pages de présentation d'entreprise génériques qui ne
débattent pas de la problématique (tradition de la cartographie des controverses,
Venturini/Latour). Même sémantique de verdict oui/non ; un `non` force toujours
`relevance=0`. Activez-le globalement via le réglage `openrouter_issue_mode`
(variable d'environnement `MWI_OPENROUTER_ISSUE_MODE`), ou pour un run donné avec
le flag `--issuecrawl` sur `land crawl`, `land readable`,
`land consolidate --llm=true` et `land llm validate` (le flag remplace la valeur
par défaut du réglage pour ce run : `TRUE` ou seul pour le mode issue, `FALSE`
pour l'invite standard).

Variables configurables par l'environnement :
- `MWI_OPENROUTER_ENABLED` (défaut `false`)
- `MWI_OPENROUTER_API_KEY`
- `MWI_OPENROUTER_MODEL` (par ex. `openai/gpt-4o-mini`, `deepseek/deepseek-v4-flash`)
- `MWI_OPENROUTER_TIMEOUT` (défaut `15` secondes)
- `MWI_OPENROUTER_MAX_WORDS` (défaut `1000`) — premiers mots d'une page envoyés au modèle ; `0` : aucune limite de mots
- `MWI_OPENROUTER_MAX_CHARS` (défaut `12000`) — seconde borne du même texte, en caractères
- `MWI_OPENROUTER_MAX_CALLS` (défaut `500`) — plafond des appels d'une exécution ; `0` : aucune limite, ce qu'une ligne dit avant le premier appel
- `MWI_OPENROUTER_BASE_URL` (défaut `https://openrouter.ai/api/v1`) — adresse de l'API, lue par chaque appel à la gate ; à changer seulement pour un service compatible ou un double de test local
- `MWI_OPENROUTER_ISSUE_MODE` (défaut `false`) — mode analyse de controverse global, pour chaque appel à la gate (`openrouter_issue_mode` dans `settings.py`)

Remarque : désactivé ou non configuré, le système se comporte exactement comme avant.

#### Validation LLM en masse (oui/non)
Valide la pertinence en masse via OpenRouter et enregistre le verdict en base (`expression.validllm`, `expression.validmodel`).

Commande :
```bash
uv run python mywi.py land llm validate --name=LAND [--limit N] [--force] [--issuecrawl[=TRUE|FALSE]]
```

Prérequis :
- Dans `settings.py` : réglez `openrouter_enabled=True` et renseignez `openrouter_api_key` et `openrouter_model`.
- Si votre base est ancienne : `uv run python mywi.py db migrate` (applique les migrations en attente).

Option `--issuecrawl` :
- `TRUE` (ou seul) force la gate en mode analyse de controverse pour ce run, `FALSE` l'invite standard (les deux remplacent la valeur par défaut du réglage `openrouter_issue_mode`). Voir [Gate de pertinence OpenRouter](#optionnel--gate-de-pertinence-openrouter-filtre-ia-ouinon).

Comportement :
- Pour chaque expression sans verdict, appelle le LLM pour obtenir une réponse oui/non.
- Enregistre `validllm` = `"oui"|"non"` (en français) et `validmodel` = slug du modèle.
  - Filtrage : ne traite que les expressions sans verdict « oui/non » dont `readable` n'est pas NULL et a une longueur ≥ `openrouter_readable_min_chars`.
  - Une page dont la langue détectée est hors des langues du land n'est pas envoyée et ne compte pas dans `--limit` ; la ligne de résumé la compte à part (`hors langue`).
  - Respecte `openrouter_readable_min_chars` et `openrouter_readable_max_chars`.
  - `--limit` est le budget du run : le nombre de pages envoyées, un appel chacune, sans nouvelle tentative (absent ou `0` : aucune limite). Le plafond par run `openrouter_max_calls_per_run` le borne aussi : à la première page que le plafond refuse, le run s'arrête sur une ligne, `OpenRouter budget reached for this run (openrouter_max_calls_per_run=N): K page(s) left without a call` (`K` compte les pages restantes dans `--limit`, sans leur appliquer le garde de langue).
  - Si le verdict est `"non"`, la `relevance` de l'expression est fixée à `0`.
  - Après la ligne de résumé, une ligne répartit les pages envoyées et les jetons rapportés par le service :
    ```
    [llm validate] calls=40 yes=31 no=7 unreadable=1 errors=1 budget_skipped=0 prompt_tokens=96112 completion_tokens=40
    ```
    `unreadable` : une réponse ni oui ni non ; `errors` : un appel en échec (délai dépassé, `429`, `5xx`), rien n'est écrit, la page revient au run suivant.
  - Code de sortie `1` quand aucune page envoyée n'a reçu de verdict (rien à valider est un succès). `--dry-run` est refusé avant tout appel, quelle que soit sa valeur hors `FALSE` (code de sortie `1`).

Option `--force` :
- Inclut aussi dans la sélection les expressions ayant déjà un verdict `"non"` (n'inclut pas les `"oui"`).

#### Enrichissement SEO Rank

La commande `land seorank` enrichit chaque expression avec la charge utile brute de l'API SEO Rank. Configurez ces clés dans `settings.py` (ou via des variables d'environnement) :

- `seorank_api_base_url` : point d'accès de base (`MWI_SEORANK_API_BASE_URL` ; `settings-example.py` fournit `https://seo-rank.my-addr.com/api2/sr+fb` ; absent ou vide, `https://seo-rank.my-addr.com/api2/moz+sr+fb`).
- `seorank_api_key` : clé API requise (`MWI_SEORANK_API_KEY` remplace la valeur par défaut).
- `seorank_timeout` : délai d'expiration des requêtes, en secondes (15 dans l'exemple ; 30 en son absence).
- `seorank_request_delay` : pause entre les appels, pour rester poli envers le fournisseur.
- `seorank_max_retries` (3) et `seorank_retry_backoff` (2.0) : tentatives par page et multiplicateur de l'attente après un délai dépassé ou une erreur réseau ; un `401`, `402` ou `403` n'est jamais retenté, et un run s'arrête après 5 pages de suite sans données.

Par défaut, la commande ne cible que les expressions avec `http_status = 200` et `relevance ≥ 1` ; passez `--http=all` ou `--minrel=0` pour élargir la sélection.

Sans clé API valide, la commande s'arrête immédiatement. Utilisez `--force` pour rafraîchir les entrées qui contiennent déjà des données dans `expression.seorank`.

Le service reçoit la clé dans le chemin de l'adresse interrogée (`BASE/CLÉ/URL`) et n'offre pas d'autre moyen. Le moteur la masque dans chaque ligne et chaque erreur qu'il imprime ; un proxy qui journalise les adresses la garderait.

#### Amorçage SerpAPI (`land urlist`)

La commande `land urlist` interroge un moteur de recherche SerpAPI (Google par défaut ;
à remplacer avec `--engine=bing|duckduckgo`) et ajoute les nouvelles URL à un land.
Configurez les valeurs suivantes dans `settings.py` ou via des variables
d'environnement :

- `serpapi_api_key` : clé API requise (`MWI_SERPAPI_API_KEY` remplace la valeur par défaut).
- `serpapi_base_url` : point d'accès de base (par défaut `https://serpapi.com/search`).
- `serpapi_timeout` : délai d'expiration HTTP, en secondes.

Les filtres de date (`--datestart`, `--dateend`, `--timestep`) sont optionnels mais,
quand ils sont utilisés, doivent être fournis sous forme de chaînes `YYYY-MM-DD`
valides, et ils exigent `--engine=google` ou `--engine=duckduckgo`. La commande
marque une pause entre les pages (`--sleep`) pour éviter les limites de débit ; ne
la mettez à `0` que pour des tests/mocks. Quand une plage de dates est fournie (ou
quand vous ajoutez `--progress`), la CLI affiche une ligne par fenêtre indiquant
les dates couvertes et le nombre d'URL renvoyées par SerpAPI.

### Tests (vue développeur)

- Suite active : les fichiers numérotés `tests/test_NN_*.py` (inventaire dans [Structure des tests](#structure-des-tests)).
- Les anciens smokes (`test_cli.py`, `test_core.py`, etc.) vivent sous `tests/legacy/`. Ils **sont** exécutés par `make test` : `pytest.ini` fixe `testpaths = tests` et pytest parcourt les sous-dossiers récursivement. (Cette ligne affirmait le contraire jusqu'en 2026-09.)
- Le conftest de `tests/conftest.py` met en place une base SQLite isolée par test, dans des répertoires temporaires.
- Voir le tableau complet des cibles Make dans la section [Tests](#tests) ci-dessus pour les points d'entrée.

### Extension

- Ajouter un export : implémenter `Export.write_<type>`, mettre à jour le contrôleur.
- Changer de langue : passer `--lang` à la création du land.
- Ajouter des en-têtes / un proxy : modifier `settings` ou patcher la logique de session.
- Tags personnalisés : utiliser la hiérarchie de tags ; l'export l'aplatit en chemins.

## Contrat d'appel par sous-processus

Ce sur quoi peut compter un programme qui lance `mywi.py` en sous-processus
(une API, un lanceur de tâches, un script shell). Chaque règle nomme les tests
qui la gardent ; une règle qu'aucun test ne garde le dit.

| Règle | Emplacement | Test |
|-------|-------------|------|
| 1. Lancer `python mywi.py <objet> <verbe> [options]` depuis la racine du dépôt, avec l'interpréteur de l'environnement du projet. Le moteur n'est pas un paquet installable : aucun point d'entrée, `[tool.uv] package = false`. | `mywi.py`, `pyproject.toml` | non gardée |
| 2. Environnement. `MYWI_DATA_DIR`, un chemin absolu, désigne où vont la base par défaut (`mwi.db`), les exports, `lands/<id>/` et `nltk_data/`, quand `settings.py` la lit comme le fait le gabarit ; vide, elle compte comme absente. La sortie standard est mise en tampon par ligne par `mywi.py` lui-même : `PYTHONUNBUFFERED=1` n'y change rien. `PYTHONDONTWRITEBYTECODE=1` évite les fichiers `.pyc` dans l'arbre du code. | `settings-example.py`, `mwi/model.py`, `mwi/core.py`, `mywi.py` | `tests/test_01_installation.py::TestSettingsTemplateEnvironment::test_empty_string_variables_fall_back_to_defaults`, `tests/test_09_url_normalize.py::TestDbOverrideDoesNotMoveExports::test_exports_stay_in_settings_data_location`, `tests/test_45_exit_code.py::TestStdoutIsLineBuffered::test_a_printed_line_survives_a_hard_exit` ; `PYTHONDONTWRITEBYTECODE` : non gardée |
| 3. `--db CHEMIN` : le chemin absolu d'un fichier qui existe. L'option rebranche la base et rien d'autre : les exports et `lands/<id>/` vont toujours dans le dossier de données. Un fichier absent sort en `1` sur `--db: file not found: <chemin>`, et n'est pas créé. Un fichier qui porte des tables sans être une base du moteur sort en `1` sur `--db: not a MyWebIntelligence database: <chemin>`, et reste tel quel. | `mwi/cli.py` (`_switch_database`) | `tests/test_09_url_normalize.py::TestDbOverride::test_switch_database_rebinds_to_new_path`, `tests/test_09_url_normalize.py::TestDbOverride::test_switch_database_missing_file_raises`, `tests/test_86_command_line_guards.py::TestDatabaseOfAnotherProgram::test_no_command_opens_it`, `tests/test_09_url_normalize.py::TestDbOverrideDoesNotMoveExports::test_exports_stay_in_settings_data_location` |
| 4. Aucune commande n'est en lecture seule pour le fichier de la base : toute commande qui s'exécute finit par `PRAGMA optimize`, qui peut écrire les statistiques du planificateur, échec compris. `search check` et `settings show` n'ouvrent pas la base. Toute commande sauf `db setup`, `db migrate`, `search check` et `settings show` lit d'abord le niveau de schéma ; quand une migration est en attente, elle sort en `1` sans s'exécuter, et sans `PRAGMA optimize`. `db migrate` sur un fichier sans table `land` sort en `1` avant que le moteur ne l'ouvre, et le laisse tel quel ; de même `db migrate` sur un fichier que SQLite ne lit pas ; de même `db migrate` sur une base laissée avec un journal chaud, sur la consigne du contrôle de niveau. | `mwi/cli.py` (`call`, `_refresh_planner_statistics`) | `tests/test_51_planner_stats.py::TestPlannerStatistics::test_command_leaves_planner_statistics_behind`, `tests/test_57_schema_level.py::TestLevelCheck::test_search_check_is_exempt`, `tests/test_66_settings_view.py::TestDispatch::test_settings_show_is_exempt`, `tests/test_45_exit_code.py::TestRealProcessExitCodes::test_lagging_database_exits_one`, `tests/test_45_exit_code.py::TestRealProcessExitCodes::test_migrate_without_a_schema_exits_one`, `tests/test_45_exit_code.py::TestRealProcessExitCodes::test_migrate_on_a_hot_journal_says_what_to_do` |
| 5. Entrée standard. Cinq sites posent une question : `db setup`, `land delete`, `land reanalyze --suppress` et les deux de `embedding reset`. `--force` la saute pour `land delete`, `land reanalyze --suppress` et `embedding reset` ; `db setup` n'a pas cette option. Une entrée standard fermée vaut refus : `Aborted (no input)`, code `1`. Un sixième, `land normalize`, ne la pose que dans un terminal : un programme donne l'`--expect` de l'aperçu, ou `--force` ; sans l'un ni l'autre, il est refusé, code `1`, par une ligne qui commence par `Refused: the plan was not reviewed`. Avec `--expect`, l'application est une seule transaction : refusée, interrompue ou arrêtée par un verrou, elle n'a rien écrit, et le fichier de `--mapping-out` n'existe pas. | `mwi/controller.py` | `tests/test_45_exit_code.py::TestRealProcessExitCodes::test_closed_stdin_aborts_without_a_traceback`, `tests/test_45_exit_code.py::TestRealProcessExitCodes::test_forced_delete_reads_no_stdin`, `tests/test_45_exit_code.py::TestRealProcessExitCodes::test_cancelled_confirmation_exits_one_and_keeps_the_land`, `tests/test_86_command_line_guards.py::TestNormalizeIsReviewed` |
| 6. Codes de sortie : `0` quand le travail est fait ou qu'il n'y avait rien à faire (un échec partiel aussi, ses erreurs comptées dans le bilan), `1` pour une exécution refusée ou en échec, `2` pour une erreur d'usage, sur une ligne de stderr sans trace. La table complète est sous **Codes de sortie**, dans les notes générales. | `mywi.py` | `tests/test_45_exit_code.py::TestRealProcessExitCodes::test_success_exits_zero`, `tests/test_45_exit_code.py::TestRealProcessExitCodes::test_business_failure_exits_one`, `tests/test_45_exit_code.py::TestRealProcessExitCodes::test_engine_usage_error_exits_two`, `tests/test_45_exit_code.py::TestRealProcessExitCodes::test_argparse_usage_error_still_exits_two` |
| 7. Reprise par relance, pour quatre commandes : `land crawl` sélectionne les pages pas encore récupérées, `land readable` celles qui ne sont pas encore passées par le pipeline lisible, `land seorank` celles sans rang SEO (sauf `--force`), et `land urlist` fusionne dans les pages déjà présentes dans le land. Une relance après une exécution tuée reprend là où elle s'est arrêtée. Aucune autre commande n'est documentée comme reprenant ainsi. | `mwi/core.py`, `mwi/readable_pipeline.py`, `mwi/controller.py` | `tests/test_41_batch_pagination.py::TestCrawlLandPagination::test_default_selection_processes_every_pending_expression` (`land crawl`) ; les trois autres : non gardée |
| 8. Effets d'import, pour toute commande sauf `--version` : le moteur charge `settings.py`, crée `<dossier de données>/nltk_data` et l'ajoute au chemin de recherche de NLTK, télécharge `punkt` et `punkt_tab` quand ils manquent (réseau), pose `SSL_CERT_FILE` s'il est absent et remplace le contexte HTTPS par défaut du processus par un contexte bâti sur `certifi`. Sans les tokenizers, il affiche un avertissement et utilise un tokenizer de repli. `--version` répond avant cet import. | `mwi/core.py`, `mywi.py` | `tests/test_55_version.py::TestVersionOption::test_loads_neither_the_cli_nor_settings` ; les autres effets : non gardée |
| 9. Toute option est déclarée pour toute commande : une option que la commande ne lit pas est acceptée sans erreur et ignorée (`land list --minrel=3` s'exécute comme `land list`). Seul un nom qu'aucune commande ne déclare est une erreur d'usage. | `mwi/cli.py` (`command_input`) | non gardée |
| 10. Scripts hors dispatch. `scripts/prune_malformed_links.py` et `scripts/reconstruct_domains.py` écrivent une base sans passer par `mywi.py` : ni garde des cascades, ni `PRAGMA optimize`, et pour le premier aucun contrôle du niveau de schéma. `scripts/sqlite_recover.sh` force un point de contrôle du WAL sur sa base d'entrée. À lancer à la main, sur une copie, sans autre écrivain. | `scripts/` | `tests/test_61_maintenance_scripts.py::TestPruneMalformedLinks::test_db_option_targets_the_given_file` ; la règle elle-même : non gardée |

---

# Licence

Ce projet est distribué sous licence MIT — voir [LICENSE](LICENSE).
