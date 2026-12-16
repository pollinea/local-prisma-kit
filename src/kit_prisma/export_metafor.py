"""Export méta-analyse R (`metafor`) et synthèse PRISMA 2020.

Garde-fou critique :
- Par défaut (`strict=True`), l'export est BLOQUÉ si au moins une étude porte
  le statut `a_verifier` ou n'est pas explicitement validée (`status == "valide"`
  avec `validated_by` renseigné).
- Produit :
  1. `etudes_validees.csv` : jeu de données propre prêt pour R / `metafor` ;
  2. `analyse_metafor.R` : script R complet (effets aléatoires REML, I², tau²,
     forest plot, funnel plot, test d'Egger, analyse de sensibilité leave-one-out) ;
  3. `prisma_2020_summary.json` et `prisma_2020_summary.md` : comptes PRISMA 2020.
"""

from __future__ import annotations

import csv
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from kit_prisma.audit import AuditLogger
from kit_prisma.extract_schema import CitationAnchorError, StudyExtraction
from kit_prisma.ingest_asreview import PrismaCounts


class UnvalidatedStudyError(RuntimeError):
    """Levée lorsque l'export est tenté avec des études non validées par un humain."""


@dataclass(slots=True)
class ExportBundlePaths:
    """Chemins des artefacts générés lors de l'export méta-analyse & PRISMA."""

    csv_path: Path
    r_script_path: Path
    prisma_json_path: Path | None = None
    prisma_md_path: Path | None = None
    exported_count: int = 0
    skipped_unvalidated: list[str] | None = None


def _format_cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, list):
        return "; ".join(str(v) for v in value)
    return str(value)


def generate_metafor_r_script(
    csv_filename: str = "etudes_validees.csv",
    *,
    effect_col: str = "effect_size",
    se_col: str = "effect_size_se",
    slab_col: str = "author_year",
    method: str = "REML",
) -> str:
    """Génère un script R (`analyse_metafor.R`) autonome et reproductible."""
    return f"""# ==============================================================================
# Analyse méta-analytique reproductible — Kit Revues systématiques & PRISMA local
# Généré automatiquement pour R / metafor (Viechtbauer, 2010)
# ==============================================================================

if (!requireNamespace("metafor", quietly = TRUE)) {{
  stop("Le paquet R 'metafor' n'est pas installé. Exécutez : install.packages('metafor')")
}}

library(metafor)

# 1. Chargement des études VALIDÉES UNIQUEMENT
donnees <- read.csv("{csv_filename}", stringsAsFactors = FALSE, fileEncoding = "UTF-8")
cat("Études chargées :", nrow(donnees), "\\n")

# Vérification de la colonne de validation humaine
if (!("status" %in% names(donnees)) || any(donnees$status != "valide")) {{
  stop("Arrêt de sécurité : des études non validées ont été détectées dans le CSV.")
}}

# Filtrer les études disposant d'une taille d'effet et d'une erreur-type numériques
donnees${effect_col} <- suppressWarnings(as.numeric(donnees${effect_col}))
donnees${se_col} <- suppressWarnings(as.numeric(donnees${se_col}))
df_es <- subset(donnees, !is.na({effect_col}) & !is.na({se_col}) & {se_col} > 0)

if (nrow(df_es) < 2) {{
  stop("Au moins 2 études avec taille d'effet (yi) et erreur-type (sei) valides sont requises.")
}}

# 2. Modèle à effets aléatoires (estimateur {method})
res <- rma(
  yi = {effect_col},
  sei = {se_col},
  data = df_es,
  slab = {slab_col},
  method = "{method}"
)

cat("\\n--- Résumé du modèle à effets aléatoires ({method}) ---\\n")
print(summary(res))

# Indicateurs clés d'hétérogénéité et d'effet combiné
synthese <- data.frame(
  k = res$k,
  estimate = as.numeric(res$beta),
  se = res$se,
  ci_lb = res$ci.lb,
  ci_ub = res$ci.ub,
  pval = res$pval,
  tau2 = res$tau2,
  I2 = res$I2,
  Q = res$QE,
  Q_pval = res$QEp
)
write.csv(synthese, "metafor_synthese.csv", row.names = FALSE, fileEncoding = "UTF-8")

# 3. Graphique en forêt (Forest plot)
png("forest_plot.png", width = 1800, height = 1200, res = 180)
forest(
  res,
  xlab = "Taille d'effet standardisée (IC 95 %)",
  mlab = paste0("Modèle à effets aléatoires (", "{method}", ", I² = ", round(res$I2, 1), "%)"),
  header = c("Étude", "Taille d'effet [IC 95 %]")
)
dev.off()

# 4. Graphique en entonnoir (Funnel plot) et biais de publication (test d'Egger)
png("funnel_plot.png", width = 1400, height = 1100, res = 180)
funnel(res, xlab = "Taille d'effet standardisée", ylab = "Erreur-type")
dev.off()

if (res$k >= 3) {{
  egger <- regtest(res, model = "rma")
  cat("\\n--- Test de régression d'Egger ---\\n")
  print(egger)
}}

# 5. Analyse de sensibilité (Leave-One-Out)
if (res$k >= 3) {{
  loo <- leave1out(res)
  write.csv(as.data.frame(loo), "metafor_leave1out.csv", row.names = TRUE, fileEncoding = "UTF-8")
}}

cat("\\nExport terminé : metafor_synthese.csv, forest_plot.png, funnel_plot.png\\n")
"""


def generate_prisma_summary(
    prisma_counts: PrismaCounts,
    *,
    validated_studies_count: int | None = None,
) -> tuple[dict[str, Any], str]:
    """Construit le résumé PRISMA 2020 (dictionnaire JSON + rapport Markdown avec diagramme Mermaid)."""
    payload = prisma_counts.to_dict()
    if validated_studies_count is not None:
        payload["studies_validated_for_synthesis"] = validated_studies_count

    reasons_md = (
        "\n".join(f"  - {reason} : {cnt}" for reason, cnt in sorted(prisma_counts.eligibility_exclusion_reasons.items()))
        if prisma_counts.eligibility_exclusion_reasons
        else "  - Aucune exclusion en texte intégral consignée"
    )

    sources_md = (
        "\n".join(f"  - `{src}` : {cnt}" for src, cnt in prisma_counts.records_identified_by_source.items())
        if prisma_counts.records_identified_by_source
        else "  - Non ventilé"
    )

    md_lines = [
        "# Synthèse du flux PRISMA 2020",
        "",
        "## Comptes exacts",
        "",
        "| Étape PRISMA 2020 | Nombre |",
        "|---|---:|",
        f"| Notices identifiées (brut) | {prisma_counts.records_identified} |",
        f"| Doublons retirés avant criblage | {prisma_counts.records_removed_duplicates} |",
        f"| Notices uniques après dédoublonnage | {prisma_counts.records_after_deduplication} |",
        f"| Notices non encore criblées | {prisma_counts.records_unscreened} |",
        f"| Notices criblées (titre / résumé) | {prisma_counts.records_screened} |",
        f"| Notices exclues au criblage | {prisma_counts.records_excluded_screening} |",
        f"| Rapports recherchés pour texte intégral | {prisma_counts.reports_sought_retrieval} |",
        f"| Rapports non récupérés | {prisma_counts.reports_not_retrieved} |",
        f"| Rapports évalués pour éligibilité | {prisma_counts.reports_assessed_eligibility} |",
        f"| Rapports exclus en texte intégral | {prisma_counts.reports_excluded_eligibility} |",
        f"| **Études incluses dans la revue** | **{prisma_counts.studies_included}** |",
    ]

    if validated_studies_count is not None:
        md_lines.append(f"| **Études validées humainement pour méta-analyse** | **{validated_studies_count}** |")

    md_lines.extend(
        [
            "",
            "## Ventilation par source",
            sources_md,
            "",
            "## Raisons d'exclusion à l'éligibilité (texte intégral)",
            reasons_md,
            "",
            "## Diagramme de flux PRISMA 2020 (Mermaid)",
            "",
            "```mermaid",
            "flowchart TD",
            f'    ID["Notices identifiées (n = {prisma_counts.records_identified})"] --> DEDUP["Doublons retirés (n = {prisma_counts.records_removed_duplicates})"]',
            f'    ID --> SCR["Notices criblées (n = {prisma_counts.records_screened})"]',
            f'    SCR --> EX1["Exclues au criblage (n = {prisma_counts.records_excluded_screening})"]',
            f'    SCR --> RET["Textes intégraux recherchés (n = {prisma_counts.reports_sought_retrieval})"]',
            f'    RET --> NRET["Non récupérés (n = {prisma_counts.reports_not_retrieved})"]',
            f'    RET --> ELIG["Évalués pour éligibilité (n = {prisma_counts.reports_assessed_eligibility})"]',
            f'    ELIG --> EX2["Exclus en texte intégral (n = {prisma_counts.reports_excluded_eligibility})"]',
            f'    ELIG --> INC["Études incluses (n = {prisma_counts.studies_included})"]',
            "```",
            "",
        ]
    )

    return payload, "\n".join(md_lines)


def export_metafor_bundle(
    extractions: list[StudyExtraction],
    output_dir: str | Path,
    *,
    prisma_counts: PrismaCounts | None = None,
    strict: bool = True,
    audit_logger: AuditLogger | None = None,
) -> ExportBundlePaths:
    """Exporte le CSV validé, le script R `analyse_metafor.R` et le résumé PRISMA 2020.

    Sécurité méthodologique :
    - Si `strict=True` (défaut), lève `UnvalidatedStudyError` dès qu'une étude n'a pas
      le statut `"valide"` ou n'indique pas de vérificateur humain (`validated_by`).
    - Si `strict=False`, exclut silencieusement les études non validées (en les listant
      dans `skipped_unvalidated`) et n'écrit dans le CSV que les études `"valide"`.
    """
    unvalidated = [
        ext.study_id
        for ext in extractions
        if ext.status != "valide" or not (ext.validated_by and ext.validated_by.strip())
    ]

    if strict and unvalidated:
        raise UnvalidatedStudyError(
            "Export méta-analyse bloqué : les études suivantes ne sont pas validées par un humain "
            f"(statut requis = 'valide' avec 'validated_by') : {', '.join(unvalidated)}"
        )

    validated_list = [
        ext
        for ext in extractions
        if ext.status == "valide" and ext.validated_by and ext.validated_by.strip()
    ]

    if not validated_list:
        raise UnvalidatedStudyError(
            "Aucune étude validée disponible pour l'export méta-analyse."
        )

    # Double vérification que chaque champ exporté conserve sa citation et sa page
    for ext in validated_list:
        for fname, field_obj in ext.fields.items():
            if not field_obj.quote.strip() or field_obj.page < 1:
                raise CitationAnchorError(
                    f"Étude '{ext.study_id}' : citation ou page manquante sur le champ '{fname}'."
                )

    out_root = Path(output_dir)
    out_root.mkdir(parents=True, exist_ok=True)

    csv_path = out_root / "etudes_validees.csv"
    r_script_path = out_root / "analyse_metafor.R"

    columns = [
        "study_id",
        "author_year",
        "country",
        "study_design",
        "n_total",
        "n_intervention",
        "n_control",
        "instruments",
        "effect_size",
        "effect_size_se",
        "main_results",
        "status",
        "validated_by",
        "validated_at",
        "source_sha256",
    ]

    with csv_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        for ext in validated_list:
            writer.writerow(
                {
                    "study_id": ext.study_id,
                    "author_year": _format_cell(ext.get_value("author_year")),
                    "country": _format_cell(ext.get_value("country")),
                    "study_design": _format_cell(ext.get_value("study_design")),
                    "n_total": _format_cell(ext.get_value("n_total")),
                    "n_intervention": _format_cell(ext.get_value("n_intervention")),
                    "n_control": _format_cell(ext.get_value("n_control")),
                    "instruments": _format_cell(ext.get_value("instruments")),
                    "effect_size": _format_cell(ext.get_value("effect_size")),
                    "effect_size_se": _format_cell(ext.get_value("effect_size_se")),
                    "main_results": _format_cell(ext.get_value("main_results")),
                    "status": ext.status,
                    "validated_by": ext.validated_by or "",
                    "validated_at": ext.validated_at or "",
                    "source_sha256": ext.source_sha256,
                }
            )

    r_script = generate_metafor_r_script(csv_filename=csv_path.name)
    r_script_path.write_text(r_script, encoding="utf-8")

    prisma_json_path: Path | None = None
    prisma_md_path: Path | None = None
    output_files: list[str | Path] = [csv_path, r_script_path]

    if prisma_counts is not None:
        prisma_payload, prisma_md = generate_prisma_summary(
            prisma_counts,
            validated_studies_count=len(validated_list),
        )
        prisma_json_path = out_root / "prisma_2020_summary.json"
        prisma_md_path = out_root / "prisma_2020_summary.md"
        prisma_json_path.write_text(
            json.dumps(prisma_payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        prisma_md_path.write_text(prisma_md, encoding="utf-8")
        output_files.extend([prisma_json_path, prisma_md_path])

    if audit_logger is not None:
        audit_logger.record(
            step="export_metafor",
            action="export_validated_studies_and_r_script",
            output_files=output_files,
            metadata={
                "strict_mode": strict,
                "exported_studies": [e.study_id for e in validated_list],
                "skipped_unvalidated": unvalidated,
            },
        )

    return ExportBundlePaths(
        csv_path=csv_path,
        r_script_path=r_script_path,
        prisma_json_path=prisma_json_path,
        prisma_md_path=prisma_md_path,
        exported_count=len(validated_list),
        skipped_unvalidated=unvalidated,
    )
