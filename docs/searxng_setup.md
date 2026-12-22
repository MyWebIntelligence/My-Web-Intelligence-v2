# SearXNG — Setup, démarrage et dépannage

SearXNG est l'instance auto-hébergée utilisée par le routeur de recherche
multi-API de MyWebIntelligence (`mywi.py search`). C'est la source primaire
gratuite, compatible avec ~250 moteurs (Google, DuckDuckGo, Qwant, Brave,
Mojeek, Startpage…).

## 1. Pré-requis

- Docker Engine ≥ 20.10
- Docker Compose v2 (commande `docker compose`)
- Port `8888` libre côté hôte, sur `127.0.0.1` : le compose ne publie le port
  que sur la boucle locale, l'instance ne répond qu'à cette machine
- `openssl`, pour générer la clé de session

## 2. Démarrage

La clé de session vient de la variable `SEARXNG_SECRET`, que le compose exige :
sans elle, `docker compose up -d` s'arrête sur un message qui la nomme. Elle se
pose une fois dans `docker/searxng/.env`, fichier ignoré par git, et n'est
écrite dans aucun fichier suivi.

```bash
cd docker/searxng
# La clé, si elle manque (un .env créé ici n'est lisible que par vous)
grep -qs "^SEARXNG_SECRET=" .env || (umask 077; printf "SEARXNG_SECRET=%s\n" "$(openssl rand -hex 32)" >> .env)
docker compose up -d
```

Une instance qui tournait avec la clé de l'ancien `settings.yml`, publique
puisqu'elle était dans un fichier suivi, reçoit ainsi une clé neuve.

Vérification :

```bash
curl -s "http://127.0.0.1:8888/search?q=test&format=json&language=fr" \
  | python3 -c "import sys, json; d = json.load(sys.stdin); \
                assert 'results' in d; print(f'{len(d[\"results\"])} OK')"
```

La réponse doit afficher `<N> OK` avec N > 0.

## 3. Arrêt et nettoyage

```bash
docker compose down            # arrêt
docker compose down -v         # arrêt + suppression des volumes
```

## 4. Configuration

| Fichier | Rôle |
|---|---|
| `docker-compose.yml` | Service, port publié sur `127.0.0.1`, montage de la config, clé exigée |
| `.env` (ignoré par git) | `SEARXNG_SECRET`, la clé de session |
| `settings.yml` | Moteurs activés, formats, locale par défaut ; aucune clé |
| `limiter.toml` | Bypass du rate-limiter pour `127.0.0.0/8` |

Les moteurs activés par défaut : `google`, `duckduckgo`, `qwant`, `brave`,
`mojeek`, `startpage`. Les moteurs Image / Vidéo / Torrent sont désactivés.

## 5. Variables d'environnement (côté MWI)

```bash
export SEARXNG_BASE_URL="http://localhost:8888"
```

`SEARXNG_BASE_URL` est lue par `mwi/search/providers/searxng.py`. Si non
définie, l'adaptateur tombe sur `settings.SEARXNG_BASE_URL` puis sur
`http://localhost:8888`.

Pour une instance placée hors du réseau local, donner une adresse `https` :
en `http`, les requêtes de recherche circulent en clair, et `search check`
l'imprime dans une ligne `Warning:`.

## 6. Dépannage

### `docker compose up -d` échoue immédiatement

- Un message qui nomme `SEARXNG_SECRET` : la clé manque dans
  `docker/searxng/.env` (section 2).
- Vérifier que le port `8888` n'est pas déjà occupé (`lsof -i :8888`).
- Inspecter les logs : `docker compose logs searxng`.

### `curl` retourne `429 Too Many Requests`

Le limiter SearXNG s'active après plusieurs requêtes rapides. Le fichier
`limiter.toml` bypass déjà `127.0.0.0/8` ; si le problème persiste, vérifier
que SearXNG lit bien le fichier (`docker compose exec searxng cat
/etc/searxng/limiter.toml`).

### `curl` retourne du HTML au lieu de JSON

`format=json` n'est pas dans la liste autorisée. Vérifier la section
`search.formats` dans `settings.yml` (doit contenir `json`).

### Aucun résultat retourné par certains moteurs

Certains moteurs (Google, Bing) appliquent une détection anti-bot agressive.
SearXNG peut être temporairement banni — patienter quelques minutes ou
basculer sur `qwant` / `mojeek` qui sont plus tolérants.

## 7. Mise à jour

L'image est désignée par la ligne `image:` de `docker-compose.yml`. Mettre à
jour, c'est changer cette référence pour celle de la version voulue (un
condensat `sha256:` ou un tag daté), puis :

```bash
cd docker/searxng
docker compose pull
docker compose up -d
```

Une référence `latest` change sans prévenir à chaque `pull` : elle ne dit pas
quelle version a servi une collecte.

## 8. Production

Pour un usage production (recherche académique en accès réseau ouvert) :

1. Changer la clé : remplacer la ligne `SEARXNG_SECRET` de
   `docker/searxng/.env`, puis `docker compose up -d`. Aucun fichier suivi ne
   porte de clé.
2. Mettre l'instance derrière un reverse-proxy avec HTTPS (Caddy, Traefik),
   sur la même machine : le port n'est publié que sur `127.0.0.1`.
3. Activer un load-balancer Docker si plusieurs instances (cf. extensions
   futures du sprint search router).
