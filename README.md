---
title: Clafoutis MVP
emoji: 📚
sdk: docker
app_port: 7860
short_description: Prototype federated portal for cultural heritage resources.
---

# Clafoutis

Portail universel de recherche IIIF avec lecture dans Mirador et connecteurs extensibles.

## Objectif

Cette application permet de :

- rechercher des objets patrimoniaux dans plusieurs institutions ;
- agréger et normaliser les résultats dans un format commun ;
- afficher une galerie homogène de résultats ;
- ouvrir directement les ressources dans Mirador à partir de leurs manifests IIIF ;
- comparer plusieurs objets dans le même viewer ;
- exposer les fonctions principales via une API REST ;
- prévoir une couche MCP sans duplication de logique métier.

## Vision produit

Le produit est structuré en trois couches :

1. **Découverte** : recherche fédérée multi-sources ;
2. **Lecture** : visualisation et comparaison dans Mirador ;
3. **Interopérabilité** : API interne normalisée et couche MCP optionnelle.

Principe fondamental :

> Mirador est la couche de lecture, jamais la couche de recherche.

## Périmètre MVP

Le MVP doit inclure :

- recherche fédérée sur un petit nombre de sources ;
- schéma de données normalisé ;
- galerie de résultats ;
- ouverture simple et multiple dans Mirador ;
- import manuel d’un manifest IIIF ou d’une URL de notice ;
- description des sources disponibles et de leurs capacités ;
- robustesse aux échecs partiels.

Le MVP n’inclut pas :

- compte utilisateur ;
- annotation persistante ;
- index mondial exhaustif ;
- moissonnage global du web patrimonial ;
- recherche OCR universelle.

## Stack technique

### Frontend

- React
- TypeScript
- Tailwind CSS
- TanStack Query
- Zustand ou Redux Toolkit
- Mirador

### Backend

- Python 3.11+
- FastAPI
- Pydantic
- httpx async

### Déploiement

- Docker
- Hugging Face Spaces

## Architecture du projet

```text
app/
  frontend/
    src/
      components/
      pages/
      hooks/
      store/
      lib/
      types/
  backend/
    app/
      api/
      services/
      connectors/
      models/
      mcp/
      utils/
      config/
  tests/
    unit/
    integration/
docs/
scripts/
Dockerfile
README.md
```

## Concepts importants

### Schéma normalisé

Toutes les sources externes sont transformées dans un schéma commun de type `NormalizedItem`.

Le schéma normalisé est le cœur du projet : l’interface ne doit pas dépendre directement des payloads bruts des institutions.

### Connecteurs

Chaque source est branchée via un connecteur indépendant.

Chaque connecteur doit implémenter une interface commune, par exemple :

- `search(query, filters, page, page_size)`
- `get_item(source_id)`
- `resolve_manifest(item_or_url)`
- `healthcheck()`
- `capabilities()`

### Succès partiel

Si une source échoue, les autres doivent quand même répondre.

Le moteur fédéré ne doit jamais échouer globalement à cause d’un seul connecteur.

## Fonctionnalités prévues

- recherche simple multi-sources ;
- filtres par institution, type, langue, période, disponibilité IIIF ;
- galerie homogène ;
- ouverture d’un résultat dans Mirador ;
- comparaison de plusieurs manifests ;
- import manuel d’URL ;
- page Sources avec capacités déclaratives ;
- couche MCP optionnelle.

## Endpoints backend prévus

- `GET /api/health`
- `GET /api/sources`
- `POST /api/search`
- `GET /api/item/{id}`
- `POST /api/resolve-manifest`
- `POST /api/import`
- `POST /api/open`

### Import d’une URL (`/api/import`)

Chaque connecteur ne reconnaît que les adresses de son institution (nom d’hôte et
forme de l’adresse). Pour les autres sites, le connecteur générique `manifest_by_url`
cherche un manifest à trois endroits : le lien lui-même, un paramètre `manifest=` ou
`iiif-content=` (liens de visionneuses), puis les suffixes courants d’une notice
(`/manifest`, `/manifest.json`, `/iiif/manifest`, `/iiif/manifest.json`).

Le manifest trouvé est ensuite **lu**. `manifest_status` donne le résultat :

- `verified` : le manifest existe, est un manifest IIIF v2 ou v3 et contient au moins
  une vue (`canvas_count`) ;
- `unverified` : le serveur n’a pas permis de conclure (délai, refus, quota) ;
  l’adresse est rendue, avec la raison dans `message` ;
- `invalid` : la réponse n’est pas un manifest affichable ; aucune adresse n’est rendue.

`/api/resolve-manifest` fait la même vérification (`resolved`, `unverified`,
`not_found`). Dans les résultats de recherche, en revanche, `manifest_url` est
l’adresse annoncée par la source, sans vérification : les vérifier toutes dépasserait
les quotas des institutions.

### Adresses fournies par l’utilisateur (SSRF)

- schémas `http` et `https` uniquement ;
- refus des hôtes locaux et des adresses privées, loopback, link-local ou réservées ;
- connexion à l’adresse IP qui vient d’être contrôlée, ce qui empêche un nom de changer
  d’adresse entre le contrôle et la requête ;
- redirections contrôlées une par une, taille et durée de lecture bornées.

Derrière un proxy sortant (`HTTPS_PROXY`), c’est lui qui résout les noms : les
restrictions réseau sont alors à poser sur ce proxy.

## Outils MCP

La couche MCP est implémentée dans `app/backend/app/mcp/`. Elle ne duplique
aucune logique métier : chaque outil est un wrapper minimal autour des
services déjà utilisés par l'API REST (specs §13).

### Outils exposés

- `search_items(query, sources?, filters?, page?, page_size?)`
- `get_item(global_id)`
- `resolve_manifest(source, source_item_id, record_url?)`
- `open_in_mirador(manifest_urls, workspace?)` : rend `reader_url`, un lien à ouvrir dans
  un navigateur (absolu si `CLAFOUTIS_PUBLIC_BASE_URL` est renseigné)
- `list_sources()`
- `import_url(url)`

### Ressources MCP

- `clafoutis://sources` — snapshot read-only des sources enregistrées
- `clafoutis://item/{global_id}` — item normalisé par identifiant global

### Prompt MCP

- `find_heritage_items(topic, sources?, iiif_only?)` — prompt réutilisable
  guidant le modèle à lancer une recherche et résumer les résultats.

### Lancement du serveur MCP

Deux transports sont disponibles. Choisir selon le client :

```bash
pip install -e '.[mcp]'

# stdio — pour les clients desktop (Claude Desktop, etc.)
clafoutis-mcp

# Streamable HTTP — pour les déploiements hébergés (HF Space, K8s, etc.)
CLAFOUTIS_MCP_HOST=0.0.0.0 CLAFOUTIS_MCP_PORT=8765 \
CLAFOUTIS_MCP_ALLOWED_HOSTS=mcp.example.org clafoutis-mcp-http
```

En HTTP, le serveur ne répond qu’aux noms d’hôte qu’on lui donne (protection contre le
DNS rebinding) ; les autres reçoivent une erreur 421. `CLAFOUTIS_MCP_ALLOWED_HOSTS` est
donc nécessaire dès que le serveur est joint autrement que par `localhost`. Pour un
client dans un navigateur, ajouter son origine à `CLAFOUTIS_MCP_ALLOWED_ORIGINS`.
Le serveur n’a pas d’authentification : à placer derrière une passerelle s’il est public.

### Exemple d'intégration Claude Desktop

```json
{
  "mcpServers": {
    "clafoutis": {
      "command": "clafoutis-mcp"
    }
  }
}
```

### Exemple client Python

Un client de démonstration est fourni :

```bash
python scripts/mcp_client_example.py --query "book of hours"
```

Le script lance le serveur en sous-processus, se connecte via stdio avec
le SDK `mcp` officiel, liste les outils/ressources/prompts et exerce
chaque surface. C'est la référence canonique pour écrire un client
Clafoutis MCP dans n'importe quel agent.

### Constituer un corpus

Avec `CLAFOUTIS_CORPUS_PATH`, le serveur MCP ajoute sept outils qui gardent la trace
d’une sélection dans un fichier SQLite :

| Outil | Rôle |
| --- | --- |
| `corpus_create(name, question)` | ouvrir un corpus et poser sa question de recherche |
| `corpus_search(corpus, query, sources?, page?, page_size?)` | chercher et verser la recherche au corpus |
| `corpus_show(corpus, decision?, limit?, offset?)` | avancement, recherches passées, notices par décision |
| `corpus_decide(corpus, item_ids, status, reason)` | retenir ou écarter des notices, motif obligatoire |
| `corpus_replay(corpus, search_id)` | relancer une recherche et voir ce qui a changé |
| `corpus_export(corpus, file_format)` | écrire un fichier `csv` ou `json` à côté de la base |
| `corpus_list()` | lister les corpus |

```json
{
  "mcpServers": {
    "clafoutis": {
      "command": "clafoutis-mcp",
      "env": {
        "CLAFOUTIS_CORPUS_PATH": "~/corpus/clafoutis.sqlite",
        "CLAFOUTIS_EUROPEANA_API_KEY": "..."
      }
    }
  }
}
```

Chaque recherche enregistre les requêtes envoyées, les réponses brutes datées avec leur
empreinte SHA-256, et l’issue de chaque source : `ok`, `degraded`, `error` ou
`not_queried`. « Rien trouvé », « en panne » et « non interrogée » restent donc distincts,
et `complete` dit si tous les résultats annoncés ont été reçus. Les décisions s’ajoutent au
journal sans effacer les précédentes. La clé Europeana est retirée des requêtes et des
réponses avant l’enregistrement ; l’empreinte porte sur la réponse ainsi enregistrée.

À la relance, une notice absente n’est déclarée disparue (`conclusive`) que si les deux
exécutions avaient reçu tous les résultats. Sinon, elle a pu seulement changer de page.

Les notices qui mènent au même manifest, donc au même objet numérisé, sont toutes gardées
et se désignent l’une l’autre (`same_object`). Une décision ne vaut que pour une notice.

Les corpus n’ont pas de contrôle d’accès : à garder sur un serveur local. L’interface web
ne les utilise pas.

## Installation locale

### Prérequis

- Python 3.11+
- Node.js 20+ ou version définie dans le projet
- npm, pnpm ou yarn
- Docker (optionnel mais recommandé)

### Backend

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e '.[dev]'
uvicorn app.main:app --app-dir app/backend --reload
```

### Frontend

```bash
cd app/frontend
npm install
npm run dev
```

Par défaut, le frontend appelle `http://localhost:8000`.

Optionnel :

```bash
VITE_API_BASE_URL=http://localhost:8000 npm run dev
```

## Variables d’environnement

Créer un fichier `.env` à partir de `.env.example`.

Variables backend principales (préfixe `CLAFOUTIS_`). Les sources sont toujours
interrogées en direct : une source en panne apparaît dans `partial_failures`, sans
résultat de remplacement.

```env
CLAFOUTIS_DEBUG=false
CLAFOUTIS_APP_HOST=0.0.0.0
CLAFOUTIS_APP_PORT=7860
CLAFOUTIS_REQUEST_TIMEOUT_SECONDS=8
CLAFOUTIS_MAX_REQUEST_BODY_BYTES=65536
CLAFOUTIS_CORS_ALLOW_ORIGINS=["http://localhost:5173"]

CLAFOUTIS_SERVE_FRONTEND=true
CLAFOUTIS_FRONTEND_DIST_DIR=app/frontend/dist

# Clé de l'API Europeana (gratuite). Sans elle, Europeana est signalée en erreur.
CLAFOUTIS_EUROPEANA_API_KEY=

# Durée de vie du cache des recherches Gallica (quota BnF : 10 recherches par minute)
CLAFOUTIS_SEARCH_CACHE_TTL_SECONDS=600

# Source fictive en mémoire, pour le développement hors ligne uniquement
CLAFOUTIS_ENABLE_MOCK_SOURCE=false

# Adresse publique de l'interface, pour les liens de lecture rendus par l'API et le MCP
CLAFOUTIS_PUBLIC_BASE_URL=

# Sites autorisés à afficher l'interface dans un cadre (directive CSP frame-ancestors)
CLAFOUTIS_FRAME_ANCESTORS="'self' https://huggingface.co"

# Serveur MCP en HTTP : noms d'hôte et origines acceptés, séparés par des virgules
CLAFOUTIS_MCP_HOST=127.0.0.1
CLAFOUTIS_MCP_PORT=8765
CLAFOUTIS_MCP_ALLOWED_HOSTS=
CLAFOUTIS_MCP_ALLOWED_ORIGINS=

# Corpus de recherche (outils MCP corpus_*) : chemin du fichier SQLite. Vide = désactivé.
# Aucun contrôle d'accès : à réserver à un serveur local et personnel.
CLAFOUTIS_CORPUS_PATH=

# Durée de vie du cache de l’état des sources (/api/sources, /api/health)
CLAFOUTIS_SOURCE_STATUS_CACHE_TTL_SECONDS=300
```

Les anciennes variables `CLAFOUTIS_*_USE_FIXTURES` n’ont plus d’effet, et `HF_TOKEN`
n’est plus lu comme clé Europeana (un vrai jeton Hugging Face aurait été envoyé à
Europeana). Le serveur l’indique au démarrage s’il les trouve.

Pour le frontend en mode dev local (Vite séparé) :

```env
VITE_API_BASE_URL=http://localhost:8000
```

## Packaging Docker (lot démo Hugging Face Spaces)

Stratégie MVP :

- image **unique** ;
- build frontend React dans une étape Node ;
- copie des assets `dist` dans l’image runtime Python ;
- backend FastAPI sert API + assets frontend (SPA fallback) sur un **port unique** ;
- sources interrogées en direct, sans données de démonstration.

L’étape Python installe `git` : `gallica-sdk`, qui n’est pas encore publié sur PyPI, est
installé depuis GitHub à un commit fixe.

### Build image

```bash
docker build -t clafoutis-mvp .
```

### Run local (démo)

```bash
docker run --rm -p 7860:7860 \
  -e PORT=7860 \
  -e CLAFOUTIS_EUROPEANA_API_KEY=... \
  clafoutis-mvp
```

Puis ouvrir :

- UI : `http://localhost:7860`
- API health : `http://localhost:7860/api/health`

### Hugging Face Spaces (Docker)

1. Créer un Space de type **Docker**.
2. Pousser ce dépôt (avec `Dockerfile`) dans le Space.
3. Définir les variables du Space (Settings -> Variables), au minimum :
   - `PORT=7860`
   - `CLAFOUTIS_PUBLIC_BASE_URL=https://<compte>-<space>.hf.space`
4. Ajouter la clé Europeana en **secret**, sous le nom `CLAFOUTIS_EUROPEANA_API_KEY`.

Le point d’entrée est `scripts/start.sh`, qui démarre Uvicorn sur `HOST/PORT` compatibles Space Docker.

## Sources prévues pour le MVP

- Gallica / BnF
- Bodleian Digital
- Europeana
- connecteur générique `manifest-by-url`

## Connecteur Gallica

Le connecteur s’appuie sur [`gallica-sdk`](https://github.com/maribakulj/gallica-sdk),
qui gère le protocole de la passerelle `openapi.bnf.fr`, les ARK et les quotas.

- Recherche des mots dans les titres, auteurs et sujets (`dc.title`, `dc.creator`,
  `dc.subject`).
- `source_item_id` est l’ARK (`ark:/12148/...`) ; `subtitle` porte la cote ;
  `institution` est l’établissement qui conserve le document.
- Un document de bibliothèque partenaire sans ARK garde son adresse d’origine, sans
  manifest, avec l’avertissement `external_document`.
- `manifest_url` désigne le manifest IIIF v3 de la passerelle.

Quotas de la BnF, par adresse IP : 10 recherches et 5 manifests par minute. Les
recherches sont gardées en cache ; quand l’attente dépasserait le délai de la recherche
fédérée, Gallica est signalée en échec avec le temps à attendre. La passerelle rend au
plus 50 résultats par page.

## Connecteur Bodleian

- Recherche de Digital Bodleian (`/search/?q=`), dont les pages de 20 résultats sont
  recomposées pour toute taille de page.
- `source_item_id` est l’identifiant de l’objet ; `subtitle` porte la cote.
- Le service ne donne pas le type d’objet : `object_type` vaut `other`.

## Connecteur Europeana

- Nécessite une clé d’API (`CLAFOUTIS_EUROPEANA_API_KEY`).
- `record_url` est reconstruite : l’adresse `guid` rendue par l’API contient la clé de
  l’appelant.
- `manifest_url` n’est donné que si la notice a un objet numérique (`edmIsShownBy`) :
  sans lui, Europeana sert un manifest vide.
- Pour les textes et images de Gallica et de la Bayerische Staatsbibliothek, c’est le
  manifest de la bibliothèque : celui d’Europeana se réduit souvent à une image pour un
  livre entier. Pour les autres fournisseurs, le manifest reste celui d’Europeana.
- L’API ne pagine pas au-delà du millième résultat.

## Tests

Les tests tournent hors réseau, sur de vraies réponses des trois services enregistrées
dans `app/tests/fixtures/recorded/` (voir le `README.md` de ce dossier).

```bash
pip install -e '.[dev,mcp]'
pytest
```

## Limites connues

- Les manifests des résultats de recherche sont annoncés, non vérifiés.
- Les filtres s’appliquent aux résultats reçus, pas à la requête envoyée aux sources :
  une page filtrée peut contenir moins de résultats que demandé.
- La déduplication ne fusionne que le même identifiant ou le même manifest.

## Principes de développement

- code modulaire ;
- typage strict ;
- séparation claire frontend / backend / connecteurs ;
- aucune duplication de logique métier entre REST et MCP ;
- Mirador utilisé uniquement comme couche de lecture ;
- tests unitaires minimum sur les connecteurs ;
- tests d’intégration minimum sur les endpoints critiques.

## Ordre de développement recommandé

1. socle backend ;
2. socle frontend ;
3. intégration Mirador minimale ;
4. import manuel ;
5. connecteurs réels ;
6. ranking, cache et robustesse ;
7. couche MCP ;
8. déploiement Docker / Hugging Face Spaces.

## État du projet

Statut actuel : en cours de développement.

## Priorité actuelle

- [x] Backend socle
- [x] Frontend socle
- [x] Intégration Mirador
- [x] Import manuel
- [x] Connecteur Gallica
- [x] Connecteurs Bodleian et Europeana
- [x] MCP
- [x] Docker / déploiement HF Spaces

## Documentation

Voir aussi :

- `AGENTS.md`
- `PLANS.md`
- `docs/specs.md`

## Contribution

Avant toute contribution :

- lire `AGENTS.md` ;
- respecter l’architecture du projet ;
- ne pas dupliquer la logique métier ;
- garder les connecteurs isolés ;
- documenter clairement tout nouveau module.
