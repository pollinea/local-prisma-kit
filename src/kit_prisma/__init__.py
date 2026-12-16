"""Kit Revues systématiques & PRISMA local (Open-Core).

Pipeline local, reproductible et auditable reliant :
- Ingestion Zotero / BibTeX / RIS et pont ASReview avec comptage PRISMA 2020 ;
- Parsing PDF ancré à la page (Docling avec fallback pypdf / texte brut) ;
- Extraction structurée locale via Ollama (avec mode --mock hors ligne),
  citation exacte et numéro de page obligatoires, statut `a_verifier` par défaut ;
- Double codage et calcul exact du Kappa de Cohen + rapport des désaccords ;
- Export méta-analyse R (`metafor`) strictement verrouillé aux études validées ;
- Journal d'audit méthodologique JSONL avec empreintes SHA-256.
"""

__version__ = "0.1.0"

from kit_prisma.audit import AuditLogger, sha256_bytes, sha256_file, sha256_text
from kit_prisma.export_metafor import (
    UnvalidatedStudyError,
    export_metafor_bundle,
    generate_metafor_r_script,
    generate_prisma_summary,
)
from kit_prisma.extract_schema import (
    CitationAnchorError,
    ExtractedField,
    ExtractionSchema,
    StudyExtraction,
    extract_study,
    validate_extraction,
)
from kit_prisma.ingest_asreview import (
    BibliographicRecord,
    PrismaCounts,
    ingest_corpus,
)
from kit_prisma.inter_rater import (
    CohenKappaResult,
    DisagreementItem,
    InterRaterReport,
    compute_cohen_kappa,
    evaluate_inter_rater,
)
from kit_prisma.parse_pdf import ParsedDocument, ParsedPage, parse_document

__all__ = [
    "__version__",
    "AuditLogger",
    "BibliographicRecord",
    "CitationAnchorError",
    "CohenKappaResult",
    "DisagreementItem",
    "ExtractedField",
    "ExtractionSchema",
    "InterRaterReport",
    "ParsedDocument",
    "ParsedPage",
    "PrismaCounts",
    "StudyExtraction",
    "UnvalidatedStudyError",
    "compute_cohen_kappa",
    "evaluate_inter_rater",
    "export_metafor_bundle",
    "extract_study",
    "generate_metafor_r_script",
    "generate_prisma_summary",
    "ingest_corpus",
    "parse_document",
    "sha256_bytes",
    "sha256_file",
    "sha256_text",
    "validate_extraction",
]
