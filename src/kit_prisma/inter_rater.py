"""Double codage, calcul exact du Kappa de Cohen et rapport des désaccords à arbitrer.

Conçu sans dépendance lourde obligatoire (Python standard uniquement) :
- Compare deux évaluateurs (Humain A vs Humain B, ou pré-extraction IA vs Humain) ;
- Calcule exactement le Kappa de Cohen (binaire ou multi-classes), le pourcentage
  d'accord brut, l'erreur-type asymptotique (Fleiss, Cohen & Everitt, 1969),
  l'intervalle de confiance à 95 % et l'interprétation de Landis & Koch (1977) ;
- Génère un rapport structuré (JSON + Markdown) listant chaque désaccord à arbitrer.
"""

from __future__ import annotations

import csv
import json
import math
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from kit_prisma.audit import AuditLogger


def interpret_landis_koch(kappa: float) -> str:
    """Interprétation standard de Landis & Koch (1977) en français."""
    if kappa < 0.0:
        return "Désaccord (inférieur au hasard)"
    if kappa <= 0.20:
        return "Accord faible (slight)"
    if kappa <= 0.40:
        return "Accord passable (fair)"
    if kappa <= 0.60:
        return "Accord modéré (moderate)"
    if kappa <= 0.80:
        return "Accord substantiel (substantial)"
    return "Accord presque parfait (almost perfect)"


@dataclass(slots=True)
class CohenKappaResult:
    """Résultat complet du calcul du Kappa de Cohen."""

    n_items: int
    n_agreements: int
    n_disagreements: int
    observed_agreement: float
    expected_agreement: float
    kappa: float
    standard_error: float | None
    ci_95_low: float | None
    ci_95_high: float | None
    interpretation: str
    categories: list[str]
    confusion_matrix: dict[str, dict[str, int]]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class DisagreementItem:
    """Désaccord identifié entre deux évaluateurs devant être arbitré."""

    record_id: str
    field: str
    rater_a_value: str
    rater_b_value: str
    title: str = ""
    arbitration_status: str = "a_arbitrer"
    arbitration_notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class InterRaterReport:
    """Rapport complet de fidélité inter-juges et liste d'arbitrage."""

    rater_a_name: str
    rater_b_name: str
    compared_field: str
    metrics: CohenKappaResult
    disagreements: list[DisagreementItem] = field(default_factory=list)
    only_in_rater_a: list[str] = field(default_factory=list)
    only_in_rater_b: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "rater_a_name": self.rater_a_name,
            "rater_b_name": self.rater_b_name,
            "compared_field": self.compared_field,
            "metrics": self.metrics.to_dict(),
            "disagreements": [d.to_dict() for d in self.disagreements],
            "only_in_rater_a": self.only_in_rater_a,
            "only_in_rater_b": self.only_in_rater_b,
        }

    def to_markdown(self) -> str:
        m = self.metrics
        ci_str = (
            f"[{m.ci_95_low:.4f}, {m.ci_95_high:.4f}]"
            if m.ci_95_low is not None and m.ci_95_high is not None
            else "N/A"
        )
        lines = [
            "# Rapport de fidélité inter-juges & arbitrage",
            "",
            f"- **Évaluateur A** : {self.rater_a_name}",
            f"- **Évaluateur B** : {self.rater_b_name}",
            f"- **Champ comparé** : `{self.compared_field}`",
            f"- **Éléments appariés (N)** : {m.n_items}",
            f"- **Accord brut ($p_o$)** : {m.observed_agreement * 100:.2f} % ({m.n_agreements}/{m.n_items})",
            f"- **Accord attendu par hasard ($p_e$)** : {m.expected_agreement * 100:.2f} %",
            f"- **Kappa de Cohen ($\\kappa$)** : **{m.kappa:.4f}** (IC 95 % : {ci_str})",
            f"- **Interprétation (Landis & Koch, 1977)** : {m.interpretation}",
            "",
            "## Matrice de confusion",
            "",
        ]

        header = "| A \\\\ B | " + " | ".join(m.categories) + " |"
        sep = "|---|" + "|".join("---:" for _ in m.categories) + "|"
        lines.extend([header, sep])
        for cat_a in m.categories:
            row_vals = [str(m.confusion_matrix[cat_a][cat_b]) for cat_b in m.categories]
            lines.append(f"| **{cat_a}** | " + " | ".join(row_vals) + " |")

        lines.extend(["", f"## Désaccords à arbitrer ({len(self.disagreements)})", ""])
        if not self.disagreements:
            lines.append("Aucun désaccord détecté : consensus complet entre les deux évaluateurs.")
        else:
            lines.append(f"| Identifiant | Titre | {self.rater_a_name} | {self.rater_b_name} | Statut |")
            lines.append("|---|---|---|---|---|")
            for item in self.disagreements:
                title_clean = item.title.replace("|", "\\|")
                lines.append(
                    f"| `{item.record_id}` | {title_clean} | `{item.rater_a_value}` | "
                    f"`{item.rater_b_value}` | `{item.arbitration_status}` |"
                )

        if self.only_in_rater_a or self.only_in_rater_b:
            lines.extend(["", "## Notices non appariées", ""])
            if self.only_in_rater_a:
                lines.append(f"- Uniquement chez {self.rater_a_name} : {', '.join(self.only_in_rater_a)}")
            if self.only_in_rater_b:
                lines.append(f"- Uniquement chez {self.rater_b_name} : {', '.join(self.only_in_rater_b)}")

        return "\n".join(lines) + "\n"


def compute_cohen_kappa(
    ratings_a: list[Any],
    ratings_b: list[Any],
    *,
    categories: list[str] | None = None,
) -> CohenKappaResult:
    """Calcule exactement le Kappa de Cohen (non pondéré) sur deux listes appariées.

    Formule exacte :
        kappa = (p_o - p_e) / (1 - p_e)
    avec :
        p_o = proportion d'accords observés
        p_e = somme_k (p_{k.} * p_{.k})
    """
    if len(ratings_a) != len(ratings_b):
        raise ValueError(
            f"Les deux séries doivent avoir la même taille ({len(ratings_a)} != {len(ratings_b)})."
        )
    n = len(ratings_a)
    if n == 0:
        raise ValueError("Impossible de calculer le Kappa de Cohen sur une liste vide.")

    seq_a = [str(v).strip() for v in ratings_a]
    seq_b = [str(v).strip() for v in ratings_b]

    if categories is not None:
        cats = list(dict.fromkeys(str(c).strip() for c in categories))
        for val in seq_a + seq_b:
            if val not in cats:
                cats.append(val)
    else:
        cats = sorted(set(seq_a) | set(seq_b))

    matrix: dict[str, dict[str, int]] = {ca: {cb: 0 for cb in cats} for ca in cats}
    for a, b in zip(seq_a, seq_b):
        matrix[a][b] += 1

    agreements = sum(matrix[c][c] for c in cats)
    disagreements = n - agreements
    p_o = agreements / n

    row_marginals = {c: sum(matrix[c][cb] for cb in cats) / n for c in cats}
    col_marginals = {c: sum(matrix[ca][c] for ca in cats) / n for c in cats}
    p_e = sum(row_marginals[c] * col_marginals[c] for c in cats)

    denom = 1.0 - p_e
    if math.isclose(denom, 0.0, abs_tol=1e-15):
        kappa = 1.0 if math.isclose(p_o, 1.0, abs_tol=1e-15) else 0.0
        se: float | None = None
        ci_low: float | None = None
        ci_high: float | None = None
    else:
        kappa = (p_o - p_e) / denom
        # Variance asymptotique exacte de Fleiss, Cohen & Everitt (1969)
        term_a = 0.0
        for c in cats:
            p_ii = matrix[c][c] / n
            term_a += p_ii * (1.0 - (row_marginals[c] + col_marginals[c]) * (1.0 - kappa)) ** 2

        term_b = 0.0
        for ca in cats:
            for cb in cats:
                if ca != cb:
                    p_ij = matrix[ca][cb] / n
                    term_b += p_ij * (col_marginals[ca] + row_marginals[cb]) ** 2
        term_b *= (1.0 - kappa) ** 2

        term_c = (kappa - p_e * (1.0 - kappa)) ** 2
        var_kappa = max(0.0, (term_a + term_b - term_c) / (n * (denom ** 2)))
        se = math.sqrt(var_kappa)
        margin = 1.959963984540054 * se
        ci_low = max(-1.0, kappa - margin)
        ci_high = min(1.0, kappa + margin)

    return CohenKappaResult(
        n_items=n,
        n_agreements=agreements,
        n_disagreements=disagreements,
        observed_agreement=p_o,
        expected_agreement=p_e,
        kappa=kappa,
        standard_error=se,
        ci_95_low=ci_low,
        ci_95_high=ci_high,
        interpretation=interpret_landis_koch(kappa),
        categories=cats,
        confusion_matrix=matrix,
    )


def load_rater_decisions(
    path: str | Path,
    *,
    id_column: str = "record_id",
    value_column: str = "decision",
    title_column: str = "title",
) -> dict[str, dict[str, str]]:
    """Charge les évaluations d'un juge depuis un CSV ou un JSON."""
    file_path = Path(path)
    records: dict[str, dict[str, str]] = {}

    if file_path.suffix.lower() == ".json":
        raw = json.loads(file_path.read_text(encoding="utf-8"))
        items = raw.get("records", raw) if isinstance(raw, dict) else raw
        if isinstance(items, dict):
            for rec_id, val in items.items():
                if isinstance(val, dict):
                    records[str(rec_id)] = {
                        "value": str(val.get(value_column, val.get("value", ""))).strip(),
                        "title": str(val.get(title_column, "")).strip(),
                    }
                else:
                    records[str(rec_id)] = {"value": str(val).strip(), "title": ""}
        elif isinstance(items, list):
            for item in items:
                rec_id = str(item.get(id_column) or item.get("study_id") or item.get("id"))
                val = item.get(value_column)
                if val is None and "fields" in item and value_column in item["fields"]:
                    val = item["fields"][value_column].get("value")
                records[rec_id] = {
                    "value": str(val if val is not None else "").strip(),
                    "title": str(item.get(title_column, "")).strip(),
                }
        return records

    with file_path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            lowered = {k.strip().lower(): (v.strip() if v is not None else "") for k, v in row.items() if k}
            rec_id = (
                lowered.get(id_column.lower())
                or lowered.get("study_id")
                or lowered.get("id")
                or ""
            )
            if not rec_id:
                continue
            val = lowered.get(value_column.lower()) or lowered.get("included") or ""
            records[rec_id] = {
                "value": val,
                "title": lowered.get(title_column.lower(), ""),
            }
    return records


def evaluate_inter_rater(
    rater_a: dict[str, Any],
    rater_b: dict[str, Any],
    *,
    rater_a_name: str = "Évaluateur A",
    rater_b_name: str = "Évaluateur B",
    compared_field: str = "decision",
    audit_logger: AuditLogger | None = None,
    output_json: str | Path | None = None,
    output_md: str | Path | None = None,
) -> InterRaterReport:
    """Compare deux dictionnaires d'évaluations indexés par `record_id` et génère le rapport."""

    def extract_val_and_title(entry: Any) -> tuple[str, str]:
        if isinstance(entry, dict):
            return str(entry.get("value", "")).strip(), str(entry.get("title", "")).strip()
        return str(entry).strip(), ""

    ids_a = set(rater_a.keys())
    ids_b = set(rater_b.keys())
    shared_ids = sorted(ids_a & ids_b)
    only_a = sorted(ids_a - ids_b)
    only_b = sorted(ids_b - ids_a)

    if not shared_ids:
        raise ValueError("Aucun identifiant commun trouvé entre les deux évaluateurs.")

    seq_a: list[str] = []
    seq_b: list[str] = []
    disagreements: list[DisagreementItem] = []

    for rec_id in shared_ids:
        val_a, title_a = extract_val_and_title(rater_a[rec_id])
        val_b, title_b = extract_val_and_title(rater_b[rec_id])
        seq_a.append(val_a)
        seq_b.append(val_b)
        if val_a != val_b:
            disagreements.append(
                DisagreementItem(
                    record_id=rec_id,
                    field=compared_field,
                    rater_a_value=val_a,
                    rater_b_value=val_b,
                    title=title_a or title_b,
                )
            )

    metrics = compute_cohen_kappa(seq_a, seq_b)
    report = InterRaterReport(
        rater_a_name=rater_a_name,
        rater_b_name=rater_b_name,
        compared_field=compared_field,
        metrics=metrics,
        disagreements=disagreements,
        only_in_rater_a=only_a,
        only_in_rater_b=only_b,
    )

    output_files: list[str | Path] = []
    if output_json is not None:
        out_j = Path(output_json)
        out_j.parent.mkdir(parents=True, exist_ok=True)
        out_j.write_text(json.dumps(report.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
        output_files.append(out_j)

    if output_md is not None:
        out_m = Path(output_md)
        out_m.parent.mkdir(parents=True, exist_ok=True)
        out_m.write_text(report.to_markdown(), encoding="utf-8")
        output_files.append(out_m)

    if audit_logger is not None:
        audit_logger.record(
            step="inter_rater",
            action="compute_cohen_kappa_and_disagreements",
            output_files=output_files,
            metadata={
                "rater_a": rater_a_name,
                "rater_b": rater_b_name,
                "compared_field": compared_field,
                "n_items": metrics.n_items,
                "observed_agreement": round(metrics.observed_agreement, 6),
                "cohen_kappa": round(metrics.kappa, 6),
                "n_disagreements": len(disagreements),
            },
        )

    return report
