"""Interface en ligne de commande (CLI) — Kit Revues systématiques & PRISMA local.

Sous-commandes :
- `ingest`      : ingère .ris / .bib / CSV ASReview, dédoublonne et calcule PRISMA 2020
- `parse`       : extrait le texte et les tableaux ancrés à la page (Docling / fallback)
- `extract`     : extraction structurée locale (Ollama ou --mock) avec statut `a_verifier`
- `validate`    : validation humaine explicite d'une extraction avant synthèse
- `inter-rater` : calcul exact du Kappa de Cohen et rapport des désaccords à arbitrer
- `export`      : export CSV validé + script R `analyse_metafor.R` + synthèse PRISMA 2020
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from kit_prisma.audit import AuditLogger
from kit_prisma.export_metafor import export_metafor_bundle
from kit_prisma.extract_schema import (
    DEFAULT_SCHEMA_PATH,
    ExtractionSchema,
    StudyExtraction,
    extract_study,
    validate_extraction,
)
from kit_prisma.ingest_asreview import PrismaCounts, ingest_corpus
from kit_prisma.inter_rater import evaluate_inter_rater, load_rater_decisions
from kit_prisma.parse_pdf import ParsedDocument, parse_document


def _get_audit_logger(path: str | None) -> AuditLogger | None:
    return AuditLogger(path) if path else None


def _cmd_ingest(args: argparse.Namespace) -> int:
    logger = _get_audit_logger(args.audit_log)
    result = ingest_corpus(
        args.inputs,
        audit_logger=logger,
        output_json=args.output,
    )
    print(json.dumps(result.prisma_counts.to_dict(), ensure_ascii=False, indent=2))
    return 0


def _cmd_parse(args: argparse.Namespace) -> int:
    logger = _get_audit_logger(args.audit_log)
    doc = parse_document(
        args.input,
        backend=args.backend,
        output_json=args.output,
        audit_logger=logger,
    )
    print(
        json.dumps(
            {
                "source_path": doc.source_path,
                "parser_backend": doc.parser_backend,
                "num_pages": doc.num_pages,
                "source_sha256": doc.source_sha256,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def _cmd_extract(args: argparse.Namespace) -> int:
    logger = _get_audit_logger(args.audit_log)
    input_path = Path(args.input)
    if input_path.suffix.lower() == ".json":
        doc = ParsedDocument.from_dict(json.loads(input_path.read_text(encoding="utf-8")))
    else:
        doc = parse_document(input_path, backend=args.backend, audit_logger=logger)

    schema = ExtractionSchema.from_json_file(args.schema)
    study_id = args.study_id or input_path.stem

    extraction = extract_study(
        doc,
        schema,
        study_id=study_id,
        mock=args.mock,
        ollama_base_url=args.ollama_url,
        ollama_model=args.model,
        prompt_version=args.prompt_version,
        strict_anchors=not args.no_strict_anchors,
        audit_logger=logger,
        output_json=args.output,
    )
    print(json.dumps(extraction.to_dict(), ensure_ascii=False, indent=2))
    return 0


def _cmd_validate(args: argparse.Namespace) -> int:
    logger = _get_audit_logger(args.audit_log)
    in_path = Path(args.input)
    extraction = StudyExtraction.from_dict(json.loads(in_path.read_text(encoding="utf-8")))
    out_path = args.output or in_path
    updated = validate_extraction(
        extraction,
        reviewer=args.reviewer,
        decision=args.decision,
        notes=args.notes,
        audit_logger=logger,
        output_json=out_path,
    )
    print(
        json.dumps(
            {
                "study_id": updated.study_id,
                "status": updated.status,
                "validated_by": updated.validated_by,
                "validated_at": updated.validated_at,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def _cmd_inter_rater(args: argparse.Namespace) -> int:
    logger = _get_audit_logger(args.audit_log)
    rater_a = load_rater_decisions(
        args.rater_a,
        id_column=args.id_col,
        value_column=args.value_col,
    )
    rater_b = load_rater_decisions(
        args.rater_b,
        id_column=args.id_col,
        value_column=args.value_col,
    )
    report = evaluate_inter_rater(
        rater_a,
        rater_b,
        rater_a_name=args.name_a,
        rater_b_name=args.name_b,
        compared_field=args.value_col,
        audit_logger=logger,
        output_json=args.output_json,
        output_md=args.output_md,
    )
    print(json.dumps(report.metrics.to_dict(), ensure_ascii=False, indent=2))
    return 0


def _cmd_export(args: argparse.Namespace) -> int:
    logger = _get_audit_logger(args.audit_log)
    extractions: list[StudyExtraction] = []
    for raw_path in args.extractions:
        p = Path(raw_path)
        data = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(data, list):
            extractions.extend(StudyExtraction.from_dict(item) for item in data)
        else:
            extractions.append(StudyExtraction.from_dict(data))

    prisma_counts: PrismaCounts | None = None
    if args.prisma_json:
        raw_prisma = json.loads(Path(args.prisma_json).read_text(encoding="utf-8"))
        counts_dict = raw_prisma.get("prisma_counts", raw_prisma)
        prisma_counts = PrismaCounts(**counts_dict)

    bundle = export_metafor_bundle(
        extractions,
        args.output_dir,
        prisma_counts=prisma_counts,
        strict=not args.allow_partial,
        audit_logger=logger,
    )
    print(
        json.dumps(
            {
                "exported_count": bundle.exported_count,
                "csv_path": str(bundle.csv_path),
                "r_script_path": str(bundle.r_script_path),
                "prisma_json_path": str(bundle.prisma_json_path) if bundle.prisma_json_path else None,
                "prisma_md_path": str(bundle.prisma_md_path) if bundle.prisma_md_path else None,
                "skipped_unvalidated": bundle.skipped_unvalidated,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="kit-prisma",
        description="Kit Revues systématiques & PRISMA local (Open-Core) — pipeline local auditable.",
    )
    parser.add_argument(
        "--audit-log",
        default="output/audit_log.jsonl",
        help="Chemin du journal d'audit JSONL (défaut: output/audit_log.jsonl).",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    # ingest
    p_ingest = subparsers.add_parser("ingest", help="Ingérer .ris/.bib/CSV ASReview et calculer PRISMA 2020.")
    p_ingest.add_argument("inputs", nargs="+", help="Fichiers d'entrée (.ris, .bib, .csv).")
    p_ingest.add_argument("-o", "--output", default="output/corpus_prisma.json", help="Sortie JSON normalisée.")
    p_ingest.set_defaults(func=_cmd_ingest)

    # parse
    p_parse = subparsers.add_parser("parse", help="Parser un PDF/texte page par page.")
    p_parse.add_argument("input", help="Fichier PDF ou texte source.")
    p_parse.add_argument("--backend", default="auto", choices=["auto", "docling", "pypdf", "plaintext"])
    p_parse.add_argument("-o", "--output", default="output/parsed_doc.json", help="Sortie JSON paginée.")
    p_parse.set_defaults(func=_cmd_parse)

    # extract
    p_ext = subparsers.add_parser("extract", help="Extraire les champs ancrés à la page (statut a_verifier).")
    p_ext.add_argument("input", help="Document source (.pdf, .txt ou JSON parsé).")
    p_ext.add_argument("--study-id", default=None, help="Identifiant unique de l'étude.")
    p_ext.add_argument("--schema", default=str(DEFAULT_SCHEMA_PATH), help="Fichier schéma JSON.")
    p_ext.add_argument("--backend", default="auto", choices=["auto", "docling", "pypdf", "plaintext"])
    p_ext.add_argument("--mock", action="store_true", help="Mode déterministe hors ligne sans Ollama.")
    p_ext.add_argument("--ollama-url", default=None, help="URL Ollama locale (ex. http://localhost:11434).")
    p_ext.add_argument("--model", default=None, help="Modèle Ollama (ex. qwen2.5:14b-instruct).")
    p_ext.add_argument("--prompt-version", default="v1.0.0", help="Version du gabarit de prompt.")
    p_ext.add_argument("--no-strict-anchors", action="store_true", help="Ne pas bloquer si une citation varie légèrement.")
    p_ext.add_argument("-o", "--output", default="output/extraction.json", help="Fichier JSON d'extraction.")
    p_ext.set_defaults(func=_cmd_extract)

    # validate
    p_val = subparsers.add_parser("validate", help="Valider humainement une extraction (`valide` ou `rejete`).")
    p_val.add_argument("input", help="Fichier JSON d'extraction à valider.")
    p_val.add_argument("--reviewer", required=True, help="Nom/identifiant du vérificateur humain.")
    p_val.add_argument("--decision", default="valide", choices=["valide", "rejete"])
    p_val.add_argument("--notes", default="", help="Notes de vérification humaine.")
    p_val.add_argument("-o", "--output", default=None, help="Chemin de sortie (défaut : écrase l'entrée).")
    p_val.set_defaults(func=_cmd_validate)

    # inter-rater
    p_irr = subparsers.add_parser("inter-rater", help="Calculer le Kappa de Cohen et lister les désaccords.")
    p_irr.add_argument("rater_a", help="Fichier CSV ou JSON de l'évaluateur A.")
    p_irr.add_argument("rater_b", help="Fichier CSV ou JSON de l'évaluateur B.")
    p_irr.add_argument("--name-a", default="Évaluateur A")
    p_irr.add_argument("--name-b", default="Évaluateur B")
    p_irr.add_argument("--id-col", default="record_id")
    p_irr.add_argument("--value-col", default="decision")
    p_irr.add_argument("--output-json", default="output/inter_rater_report.json")
    p_irr.add_argument("--output-md", default="output/inter_rater_report.md")
    p_irr.set_defaults(func=_cmd_inter_rater)

    # export
    p_exp = subparsers.add_parser("export", help="Exporter le CSV validé, analyse_metafor.R et PRISMA 2020.")
    p_exp.add_argument("extractions", nargs="+", help="Fichier(s) JSON d'extractions validées.")
    p_exp.add_argument("--prisma-json", default=None, help="JSON issu de `ingest` pour le résumé PRISMA 2020.")
    p_exp.add_argument("-o", "--output-dir", default="output/metafor_bundle", help="Répertoire d'export.")
    p_exp.add_argument(
        "--allow-partial",
        action="store_true",
        help="Exclure les études non validées au lieu de bloquer l'export.",
    )
    p_exp.set_defaults(func=_cmd_export)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
