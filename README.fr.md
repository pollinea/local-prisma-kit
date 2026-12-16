# Local PRISMA Kit

> **Langue / Language :** [English](README.md) · **Français (Québec / Canada)**

**Pipeline hors ligne et ancré à la page pour revues systématiques et méta-analyses** conforme à **PRISMA 2020** et conçu pour une synthèse reproductible dans **R (`metafor`)** — pensé pour les laboratoires de recherche en psychologie, en santé publique, en sciences cliniques et en sciences sociales.

> **Principe directeur : l'IA assiste ; l'humain arbitre et valide.**  
> Aucun PDF d'étude, aucune décision de triage ni aucune métadonnée clinique ne quitte votre poste de travail ou votre serveur institutionnel. Chaque valeur extraite doit être ancrée à une **citation textuelle (verbatim) et à un numéro de page exact**, porte par défaut le statut **`a_verifier`** (en attente de vérification humaine), et tout export vers R `metafor` est **strictement verrouillé** tant qu'un évaluateur humain n'a pas explicitement validé chaque étude.

---

## Architecture du pipeline

Local PRISMA Kit relie des outils scientifiques ouverts éprouvés au sein d'un pipeline local complet et auditable de bout en bout :

```text
Zotero / PubMed / PsycINFO (.ris, .bib) + ASReview LAB (.csv)
        │
        ▼
[1] ingest_asreview.py   ──► Déduplication par DOI et titre normalisé + décomptes PRISMA 2020 exacts
        │
        ▼
[2] parse_pdf.py         ──► Analyse PDF ancrée à la page (Docling + repli pypdf / texte brut)
        │
        ▼
[3] extract_schema.py    ──► Extraction structurée locale (Ollama ou --mock déterministe)
        │                    • Schéma JSON configurable (schemas/psychologie_sante.json)
        │                    • Citation verbatim + numéro de page exact obligatoires par champ
        │                    • Statut `a_verifier` imposé avant la validation humaine
        ▼
[4] inter_rater.py       ──► Double codage et fidélité interjuges
        │                    • Kappa de Cohen exact + IC à 95 % de Fleiss-Cohen-Everitt (1969)
        │                    • Barème de Landis et Koch (1977) + rapport de désaccords JSON/Markdown
        ▼
[5] export_metafor.py    ──► Trousse de méta-analyse R (`metafor`) + sommaire PRISMA 2020
        │                    • Verrou humain bloquant toute étude non validée (`a_verifier`)
        │                    • `etudes_validees.csv` + script `analyse_metafor.R` prêt à exécuter
        │                    • `prisma_2020_summary.json` et `prisma_2020_summary.md`
        ▼
[6] audit.py             ──► Journal d'audit JSONL en ajout seul (empreintes SHA-256, versions modèle/invite, UTC)
```

---

## Capacités clés

- **Ingestion RIS, BibTeX et ASReview LAB (`ingest_asreview.py`)** : fusionne les exports bibliographiques (`.ris`, `.bib`) avec les décisions de triage d'ASReview LAB (`.csv`), déduplique les notices par DOI et par titre normalisé, et calcule les décomptes PRISMA 2020 exacts d'identification, de sélection et d'inclusion.
- **Analyse PDF ancrée à la page avec Docling (`parse_pdf.py`)** : extrait le texte structuré et les tableaux ancrés aux numéros de page exacts grâce à [Docling](https://github.com/DS4SD/docling), avec repli transparent vers `pypdf` ou le texte brut paginé dans les environnements légers.
- **Extraction structurée locale avec Ollama (`extract_schema.py`)** : exécute localement une extraction guidée par schéma sur une instance Ollama (ou en mode `--mock` déterministe hors ligne pour l'intégration continue et les tests). L'ancrage strict des citations vérifie que chaque valeur non nulle extraite comporte une citation textuelle (verbatim) et un numéro de page valide présents dans le document source.
- **Verrou de validation humaine (`validate` et `export_metafor.py`)** : toutes les extractions assistées par l'IA démarrent au statut `a_verifier`. Par défaut (`strict=True`), `kit-prisma export` lève une erreur et refuse de générer les fichiers de méta-analyse si une étude n'a pas reçu de validation humaine explicite (`status == "valide"` avec attribution à un évaluateur). Utilisez `--allow-partial` uniquement si vous souhaitez exclure délibérément de l'export les études non validées.
- **Kappa de Cohen exact et arbitrage des désaccords (`inter_rater.py`)** : compare deux évaluateurs (Humain A c. Humain B, ou pré-extraction IA c. Humain) sur des décisions binaires ou multiclasses à l'aide de la seule bibliothèque standard de Python. Calcule le kappa de Cohen exact ($\kappa$), l'accord observé et attendu ($p_o$, $p_e$), l'erreur type asymptotique et l'intervalle de confiance à 95 % selon Fleiss, Cohen et Everitt (1969), l'interprétation selon Landis et Koch (1977), la matrice de confusion, ainsi qu'un rapport de désaccords exploitable en JSON et en Markdown pour l'arbitrage.
- **Export reproductible pour R `metafor` (`export_metafor.py`)** : génère `etudes_validees.csv`, les artefacts de synthèse PRISMA 2020 (`prisma_2020_summary.json`, `prisma_2020_summary.md`) et un script autonome `analyse_metafor.R` qui revérifie le statut de validation humaine, ajuste un modèle à effets aléatoires REML ($I^2$, $\tau^2$, $Q$) et produit les graphiques en forêt (*forest plots*), les graphiques en entonnoir (*funnel plots*), le test de régression d'Egger et les analyses de sensibilité par retrait successif (*leave-one-out*).
- **Piste d'audit cryptographique (`audit.py`)** : consigne chaque étape du pipeline dans un journal JSONL en ajout seul comprenant les horodatages UTC, les empreintes SHA-256 des fichiers, les identifiants de schéma, les étiquettes de modèles Ollama, les versions d'invites et les validations des évaluateurs — prêt pour les comités d'éthique de la recherche (CÉR / IRB / REB), l'archivage PROSPERO/OSF et l'évaluation par les pairs.

---

## Démarrage rapide (100 % local et hors ligne)

### 1. Installation Python

Le cœur du pipeline ne requiert **aucune dépendance tierce lourde** (bibliothèque standard Python 3.10+) pour l'ingestion du corpus, le kappa de Cohen exact, la journalisation d'audit, l'extraction `--mock` et l'export R `metafor`.

```bash
git clone https://github.com/pollinea/local-prisma-kit.git
cd local-prisma-kit
cp .env.example .env

# Installation légère (CLI, tests unitaires, ingestion, kappa de Cohen, mode --mock, export R)
pip install -e ".[dev]"

# Installation complète avec Docling, pypdf, ASReview, httpx et Pydantic
pip install -e ".[full,dev]"
```

### 2. Démarrer la pile Docker Compose locale

Le fichier `docker-compose.yml` inclus exécute trois services locaux isolés sur un réseau pont privé (`prisma_local_net`) :

- `ollama` — moteur d'exécution LLM local lié à `127.0.0.1:11434`
- `asreview` — interface de triage par apprentissage actif ASReview LAB liée à `127.0.0.1:5000`
- `kit-prisma` — conteneur CLI reproductible (`--profile cli`) montant `./data`, `./output` et `./schemas`

```bash
docker compose up -d ollama asreview
docker compose exec ollama ollama pull qwen2.5:14b-instruct
```

Ouvrez ASReview LAB localement à l'adresse `http://127.0.0.1:5000` pour réaliser le triage titres/résumés par apprentissage actif, puis exportez vos décisions de sélection en format CSV dans `./data/`.

### 3. Flux de travail CLI de bout en bout

```bash
# 1. Ingestion RIS + BibTeX + CSV ASReview LAB -> corpus dédupliqué et décomptes PRISMA 2020
kit-prisma ingest data/pubmed.ris data/zotero.bib data/asreview_export.csv \
  -o output/corpus_prisma.json

# 2. (Optionnel) Analyser un PDF en artefact JSON ancré à la page (Docling / pypdf / texte brut)
kit-prisma parse data/study_01.pdf --backend auto -o output/study_01_parsed.json

# 3. Lancer l'extraction structurée ancrée à la page (ajouter --mock pour tester hors ligne sans Ollama)
kit-prisma extract data/study_01.pdf --study-id tremblay2024 --mock \
  -o output/tremblay2024.json

# 4. Validation humaine explicite (fait passer le statut de `a_verifier` à `valide` ou `rejete`)
kit-prisma validate output/tremblay2024.json \
  --reviewer "Dre Sophie Gagnon" \
  --decision valide \
  --notes "Taille d'effet et taille d'échantillon vérifiées aux pp. 1-4"

# 5. Fidélité interjuges (Humain A c. Humain B, ou IA c. Humain) + rapport de désaccords
kit-prisma inter-rater data/rater_a.csv data/rater_b.csv \
  --name-a "Évaluateur A" --name-b "Évaluateur B" \
  --output-json output/kappa.json \
  --output-md output/disagreements.md

# 6. Exporter la trousse R (`metafor`) + sommaire PRISMA 2020 (bloqué si une étude n'est pas validée)
kit-prisma export output/tremblay2024.json output/bouchard2023.json \
  --prisma-json output/corpus_prisma.json \
  -o output/metafor_bundle
```

Exécutez localement le script R de méta-analyse généré :

```bash
cd output/metafor_bundle
Rscript analyse_metafor.R
```

### 4. Exécuter la suite de tests unitaires hors ligne

```bash
# Linux / macOS
PYTHONPATH=src python -m unittest discover -s tests -v

# Windows PowerShell
$env:PYTHONPATH = "src"; python -m unittest discover -s tests -v

# Ou avec pytest
pytest -v
```

---

## Structure du dépôt

```text
local-prisma-kit/
├── LICENSE                         # Licence GNU Affero General Public License v3.0 (AGPL-3.0-only)
├── COMMERCIAL-LICENSE.md           # Licence commerciale, marque Pollinea et avis au chercheur principal
├── CITATION.cff                    # Métadonnées de citation académique lisibles par machine (CFF 1.2.0)
├── README.md                       # Documentation du projet (anglais)
├── README.fr.md                    # Documentation en français (Québec / Canada)
├── .env.example                    # Configuration locale de l'environnement (Ollama, schéma, audit)
├── .gitignore                      # Règles d'exclusion renforcées (données de recherche, PDF, CSV, journaux)
├── pyproject.toml                  # Configuration du paquet Python (cœur + [full], [pdf], [dev])
├── Dockerfile                      # Image de conteneur CLI reproductible
├── docker-compose.yml              # Pile locale isolée : ollama + asreview + kit-prisma
├── schemas/
│   └── psychologie_sante.json      # Schéma d'extraction par défaut (psychologie et sciences de la santé)
├── src/kit_prisma/
│   ├── __init__.py
│   ├── audit.py                    # Journal d'audit JSONL en ajout seul avec empreintes SHA-256
│   ├── ingest_asreview.py          # Ingestion RIS / BibTeX / CSV ASReview et décomptes PRISMA 2020
│   ├── parse_pdf.py                # Analyseur Docling ancré à la page + repli pypdf / texte brut
│   ├── extract_schema.py           # Extraction locale Ollama/--mock avec ancrage strict citation/page
│   ├── inter_rater.py              # Kappa de Cohen exact (IC 95 % Fleiss-Cohen-Everitt) et désaccords
│   ├── export_metafor.py           # Export CSV verrouillé + script R `metafor` + synthèse PRISMA 2020
│   └── cli.py                      # Interface en ligne de commande `kit-prisma`
└── tests/
    └── test_prisma.py              # Suite de tests unitaires 100 % hors ligne
```

---

## Licence (double licence : GNU AGPLv3 + commerciale)

Local PRISMA Kit est offert sous double licence par **Pollinea** :

1. **Code source ouvert — GNU AGPLv3 ([`LICENSE`](LICENSE))** : libre d'utilisation, d'inspection, de modification et d'auto-hébergement pour la recherche universitaire, les revues systématiques individuelles et les projets ouverts, à condition que toute modification ou tout déploiement accessible en réseau respecte les obligations de gauche d'auteur (*copyleft*) de la **GNU Affero General Public License v3.0 (`AGPL-3.0-only`)**.
2. **Licence commerciale ([`COMMERCIAL-LICENSE.md`](COMMERCIAL-LICENSE.md))** : requise si vous souhaitez intégrer Local PRISMA Kit dans un produit propriétaire, exploiter une plateforme SaaS ou hébergée commerciale à code fermé sans publier votre code source sous AGPLv3, ou bénéficier d'une indemnisation juridique institutionnelle et d'un soutien entreprise. Communiquez avec **[pollinea.app](https://pollinea.app)** pour obtenir une licence commerciale.

> **Avis de marque de commerce** : **Pollinea**, ainsi que le nom et l'image de marque Pollinea, sont des marques de commerce de Pollinea. La licence GNU AGPLv3 confère des droits uniquement sur le code source du logiciel et n'accorde aucune autorisation d'utiliser les marques de commerce de Pollinea pour endosser, commercialiser ou rebaptiser des produits dérivés sans consentement écrit préalable. Consultez [`COMMERCIAL-LICENSE.md`](COMMERCIAL-LICENSE.md) pour tous les détails ainsi que l'avis de responsabilité académique et du chercheur principal.

---

## Déploiement clé en main en laboratoire et SLA institutionnel

Chaque ligne du pipeline méthodologique est ouverte et vérifiable pour les comités d'éthique et les publications évaluées par les pairs. Pour les **laboratoires universitaires, instituts de recherche hospitaliers, unités d'évaluation des technologies et des modes d'intervention en santé (ÉTMIS / HTA) et équipes de synthèse des connaissances** qui privilégient une infrastructure clé en main et un accompagnement continu, **Pollinea** offre des forfaits de déploiement géré et d'entente de niveau de service (SLA) sur **[https://pollinea.app](https://pollinea.app)** :

- **Déploiement institutionnel renforcé** : mise en place sur serveur GPU isolé (*air-gapped*) ou sur site (*on-premise*) (Docker, Ollama, ASReview LAB, politiques réseau et authentification unique SSO institutionnelle) avec aucune sortie de données hors de votre réseau hospitalier ou universitaire.
- **Calibration de schémas d'extraction sur mesure** : schémas JSON d'extraction et règles de validation adaptés à la psychologie, aux sciences infirmières, à la réadaptation, à la médecine clinique, à l'éducation et aux grilles d'évaluation du risque de biais (RoB 2, ROBINS-I, Newcastle-Ottawa).
- **Formation des équipes de recherche et SLA** : ateliers pratiques sur les flux de travail PRISMA 2020, l'arbitrage en double codage, l'archivage de la piste d'audit sur OSF/PROSPERO et le soutien technique prioritaire encadré par une entente de niveau de service (SLA) institutionnelle.

---

## Citation

Si vous utilisez Local PRISMA Kit dans une revue systématique, une méta-analyse ou un article méthodologique, veuillez citer ce dépôt à l'aide des métadonnées contenues dans [`CITATION.cff`](CITATION.cff) :

```bibtex
@software{plante2026localprismakit,
  author  = {Plante, Beno\^{i}t},
  title   = {Local PRISMA Kit: Offline, Page-Anchored Systematic Review and Meta-Analysis Pipeline},
  version = {0.1.0},
  year    = {2026},
  license = {AGPL-3.0-only},
  url     = {https://github.com/pollinea/local-prisma-kit}
}
```
