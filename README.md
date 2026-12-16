# Local PRISMA Kit

> **Language / Langue:** **English** · [Français (Québec / Canada)](README.fr.md)

**Offline, page-anchored systematic review and meta-analysis pipeline** for **PRISMA 2020** workflows and reproducible **R (`metafor`)** synthesis—built for research labs in psychology, public health, clinical sciences, and social sciences.

> **Guiding Principle: AI assists; humans adjudicate and validate.**  
> No study PDFs, screening decisions, or patient-level metadata ever leave your workstation or institutional server. Every extracted value must be anchored to a **verbatim quote and exact page number**, carries the status **`a_verifier`** (pending human verification) by default, and any export to R `metafor` is **hard-locked** until a human reviewer explicitly validates each study.

---

## Pipeline Architecture

Local PRISMA Kit connects proven open-source scientific tools into an end-to-end, auditable local pipeline:

```text
Zotero / PubMed / PsycINFO (.ris, .bib) + ASReview LAB (.csv)
        │
        ▼
[1] ingest_asreview.py   ──► DOI & normalized-title deduplication + exact PRISMA 2020 counts
        │
        ▼
[2] parse_pdf.py         ──► Page-anchored PDF parsing (Docling + pypdf / plaintext fallback)
        │
        ▼
[3] extract_schema.py    ──► Local structured extraction (Ollama or deterministic --mock)
        │                    • Configurable JSON schema (schemas/psychologie_sante.json)
        │                    • Mandatory verbatim quote + exact page number per field
        │                    • Enforced `a_verifier` status prior to human sign-off
        ▼
[4] inter_rater.py       ──► Dual coding & inter-rater reliability
        │                    • Exact Cohen's Kappa + Fleiss-Cohen-Everitt (1969) 95% CI
        │                    • Landis & Koch (1977) benchmark + JSON/Markdown disagreement report
        ▼
[5] export_metafor.py    ──► R (`metafor`) meta-analysis bundle + PRISMA 2020 summary
        │                    • Human-in-the-loop lock blocking unvalidated (`a_verifier`) studies
        │                    • `etudes_validees.csv` + ready-to-run `analyse_metafor.R`
        │                    • `prisma_2020_summary.json` & `prisma_2020_summary.md`
        ▼
[6] audit.py             ──► Append-only JSONL audit log (SHA-256 corpus hashes, model/prompt versions, UTC)
```

---

## Key Capabilities

- **RIS, BibTeX & ASReview LAB Ingestion (`ingest_asreview.py`)**: Merges bibliographic exports (`.ris`, `.bib`) with ASReview LAB screening decisions (`.csv`), deduplicates records by DOI and normalized title, and computes exact PRISMA 2020 identification, screening, and inclusion counts.
- **Docling Page-Anchored Parsing (`parse_pdf.py`)**: Extracts structured text and tables anchored to exact page numbers using [Docling](https://github.com/DS4SD/docling), with graceful fallback to `pypdf` or paginated plaintext when running in lightweight environments.
- **Local Ollama Structured Extraction (`extract_schema.py`)**: Runs schema-guided extraction locally against an Ollama instance (or offline deterministic `--mock` mode for CI/testing). Strict citation anchoring verifies that every non-null extracted value includes a verbatim quote and valid page number present in the source document.
- **Human-in-the-Loop Validation Lock (`validate` & `export_metafor.py`)**: All AI-assisted extractions start as `a_verifier`. By default (`strict=True`), `kit-prisma export` raises an error and refuses to generate meta-analysis files if any study lacks explicit human validation (`status == "valide"` with reviewer attribution). Use `--allow-partial` only when you intentionally want unvalidated studies excluded from the export.
- **Exact Cohen's Kappa & Disagreement Arbitration (`inter_rater.py`)**: Compares two raters (Human A vs. Human B, or AI pre-extraction vs. Human) on binary or multi-class decisions using Python's standard library only. Computes exact Cohen's Kappa ($\kappa$), observed/expected agreement ($p_o$, $p_e$), asymptotic standard error and 95% confidence intervals per Fleiss, Cohen & Everitt (1969), Landis & Koch (1977) interpretation, confusion matrix, and an actionable JSON + Markdown disagreement report for adjudication.
- **Reproducible R `metafor` Export (`export_metafor.py`)**: Emits `etudes_validees.csv`, PRISMA 2020 summary artifacts (`prisma_2020_summary.json`, `prisma_2020_summary.md`), and a standalone `analyse_metafor.R` script that re-verifies human validation status, fits a REML random-effects model ($I^2$, $\tau^2$, $Q$), and generates forest plots, funnel plots, Egger's regression test, and leave-one-out sensitivity analyses.
- **Cryptographic Audit Trail (`audit.py`)**: Records every pipeline step in an append-only JSONL log with UTC timestamps, SHA-256 file hashes, schema identifiers, Ollama model tags, prompt versions, and reviewer sign-offs—ready for ethics boards (IRB/REB), PROSPERO/OSF archiving, and peer review.

---

## Quick Start (100% Local & Offline)

### 1. Python Installation

The core pipeline requires **zero heavy third-party dependencies** (Python 3.10+ standard library) for corpus ingestion, exact Cohen's Kappa, audit logging, `--mock` extraction, and R `metafor` export.

```bash
git clone https://github.com/pollinea/local-prisma-kit.git
cd local-prisma-kit
cp .env.example .env

# Lightweight install (CLI, unit tests, ingestion, Cohen's Kappa, --mock mode, R export)
pip install -e ".[dev]"

# Full install with Docling, pypdf, ASReview, httpx, and Pydantic
pip install -e ".[full,dev]"
```

### 2. Start the Local Docker Compose Stack

The included `docker-compose.yml` runs three isolated local services on a private bridge network (`prisma_local_net`):

- `ollama` — Local LLM runtime bound to `127.0.0.1:11434`
- `asreview` — ASReview LAB active-learning screening UI bound to `127.0.0.1:5000`
- `kit-prisma` — Reproducible CLI container (`--profile cli`) mounting `./data`, `./output`, and `./schemas`

```bash
docker compose up -d ollama asreview
docker compose exec ollama ollama pull qwen2.5:14b-instruct
```

Open ASReview LAB locally at `http://127.0.0.1:5000` to conduct active-learning title/abstract screening, then export your screening decisions as CSV into `./data/`.

### 3. End-to-End CLI Workflow

```bash
# 1. Ingest RIS + BibTeX + ASReview LAB CSV -> deduplicated corpus & PRISMA 2020 counts
kit-prisma ingest data/pubmed.ris data/zotero.bib data/asreview_export.csv \
  -o output/corpus_prisma.json

# 2. (Optional) Parse a PDF into a page-anchored JSON artifact (Docling / pypdf / plaintext)
kit-prisma parse data/study_01.pdf --backend auto -o output/study_01_parsed.json

# 3. Run page-anchored structured extraction (add --mock to test offline without Ollama)
kit-prisma extract data/study_01.pdf --study-id tremblay2024 --mock \
  -o output/tremblay2024.json

# 4. Explicit human sign-off (transitions status from `a_verifier` to `valide` or `rejete`)
kit-prisma validate output/tremblay2024.json \
  --reviewer "Dr. Sophie Gagnon" \
  --decision valide \
  --notes "Verified effect size and sample size on pp. 1-4"

# 5. Inter-rater reliability (Human A vs. Human B, or AI vs. Human) + disagreement report
kit-prisma inter-rater data/rater_a.csv data/rater_b.csv \
  --name-a "Reviewer A" --name-b "Reviewer B" \
  --output-json output/kappa.json \
  --output-md output/disagreements.md

# 6. Export R (`metafor`) bundle + PRISMA 2020 summary (blocked if any study is unvalidated)
kit-prisma export output/tremblay2024.json output/bouchard2023.json \
  --prisma-json output/corpus_prisma.json \
  -o output/metafor_bundle
```

Run the generated R meta-analysis script locally:

```bash
cd output/metafor_bundle
Rscript analyse_metafor.R
```

### 4. Run the Offline Unit Test Suite

```bash
# Linux / macOS
PYTHONPATH=src python -m unittest discover -s tests -v

# Windows PowerShell
$env:PYTHONPATH = "src"; python -m unittest discover -s tests -v

# Or with pytest
pytest -v
```

---

## Repository Structure

```text
local-prisma-kit/
├── LICENSE                         # GNU Affero General Public License v3.0 (AGPL-3.0-only)
├── COMMERCIAL-LICENSE.md           # Commercial licensing, Pollinea trademark & PI disclaimer
├── CITATION.cff                    # Machine-readable academic citation metadata (CFF 1.2.0)
├── README.md                       # Project documentation (English)
├── README.fr.md                    # Documentation en français (Québec / Canada)
├── .env.example                    # Local environment configuration (Ollama, schema, audit)
├── .gitignore                      # Hardened ignore rules (research data, PDFs, CSVs, audit logs)
├── pyproject.toml                  # Python package configuration (core + [full], [pdf], [dev])
├── Dockerfile                      # Reproducible CLI container image
├── docker-compose.yml              # Isolated local stack: ollama + asreview + kit-prisma
├── schemas/
│   └── psychologie_sante.json      # Default extraction schema (psychology & health sciences)
├── src/kit_prisma/
│   ├── __init__.py
│   ├── audit.py                    # Append-only JSONL audit logger with SHA-256 digests
│   ├── ingest_asreview.py          # RIS / BibTeX / ASReview CSV ingestion & PRISMA 2020 counts
│   ├── parse_pdf.py                # Docling page-anchored parser + pypdf/plaintext fallback
│   ├── extract_schema.py           # Local Ollama/--mock extraction with strict quote/page anchors
│   ├── inter_rater.py              # Exact Cohen's Kappa (Fleiss-Cohen-Everitt 95% CI) & disagreements
│   ├── export_metafor.py           # Validation-locked CSV + R `metafor` script + PRISMA 2020 export
│   └── cli.py                      # `kit-prisma` command-line interface
└── tests/
    └── test_prisma.py              # 100% offline unit test suite
```

---

## Licensing (Dual-Licensed: GNU AGPLv3 + Commercial)

Local PRISMA Kit is dual-licensed by **Pollinea**:

1. **Open Source — GNU AGPLv3 ([`LICENSE`](LICENSE))**: Free to use, inspect, modify, and self-host for academic research, individual systematic reviews, and open-source projects, provided that any modifications or network-accessible deployments comply with the copyleft obligations of the **GNU Affero General Public License v3.0 (`AGPL-3.0-only`)**.
2. **Commercial License ([`COMMERCIAL-LICENSE.md`](COMMERCIAL-LICENSE.md))**: Required if you wish to embed Local PRISMA Kit into a proprietary product, operate a closed-source or commercial SaaS/hosted platform without releasing your source code under AGPLv3, or require institutional legal indemnification and enterprise support. Contact **[pollinea.app](https://pollinea.app)** to obtain a commercial license.

> **Trademark Notice**: **Pollinea** and the Pollinea name and branding are trademarks of Pollinea. The GNU AGPLv3 license grants rights to the software source code only and does not grant permission to use the Pollinea trademarks to endorse, market, or rebrand derivative products without prior written consent. See [`COMMERCIAL-LICENSE.md`](COMMERCIAL-LICENSE.md) for full details and the academic/Principal Investigator responsibility disclaimer.

---

## Turnkey Lab Deployment & Institutional SLA

Every line of the methodological pipeline is open and verifiable for ethics boards and peer-reviewed publications. For **university laboratories, hospital research institutes, health technology assessment (HTA) units, and evidence-synthesis teams** that prefer turnkey infrastructure and ongoing support, **Pollinea** offers managed deployment and SLA packages via **[https://pollinea.app](https://pollinea.app)**:

- **Hardened Institutional Deployment**: Air-gapped or on-premise GPU server setup (Docker, Ollama, ASReview LAB, institutional SSO/network policies) with zero data egress outside your hospital or university network.
- **Custom Extraction Schema Calibration**: Tailored JSON extraction schemas and validation rules for psychology, nursing, rehabilitation, clinical medicine, education, and risk-of-bias frameworks (RoB 2, ROBINS-I, Newcastle-Ottawa).
- **Research Team Training & SLA**: Hands-on workshops on PRISMA 2020 workflows, dual-coding arbitration, OSF/PROSPERO audit-trail archiving, and priority engineering support under an institutional SLA.

---

## Citation

If you use Local PRISMA Kit in a systematic review, meta-analysis, or methodological paper, please cite this repository using the metadata in [`CITATION.cff`](CITATION.cff):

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
