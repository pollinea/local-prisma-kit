"""Ingestion bibliographique (.ris, .bib, CSV ASReview), dédoublonnage et comptes PRISMA 2020.

Fonctionnalités :
- Lecture et normalisation de fichiers RIS (Zotero, PubMed, PsycINFO, Ovid),
  BibTeX (.bib) et exports CSV d'ASReview LAB ;
- Dédoublonnage déterministe par DOI normalisé, puis par titre normalisé ;
- Fusion des décisions de criblage (inclusion/exclusion, raisons d'exclusion, étape) ;
- Calcul exact des compteurs requis pour le diagramme de flux PRISMA 2020.
"""

from __future__ import annotations

import csv
import json
import re
import unicodedata
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from kit_prisma.audit import AuditLogger, sha256_text


def normalize_doi(doi: str | None) -> str:
    """Normalise un DOI (minuscules, sans préfixe URL ni ponctuation finale)."""
    if not doi:
        return ""
    cleaned = doi.strip().lower()
    cleaned = re.sub(r"^https?://(dx\.)?doi\.org/", "", cleaned)
    cleaned = re.sub(r"^doi:\s*", "", cleaned)
    cleaned = cleaned.strip().rstrip(".")
    return cleaned


def normalize_title(title: str | None) -> str:
    """Normalise un titre pour comparaison insensible aux accents, à la casse et à la ponctuation."""
    if not title:
        return ""
    decomposed = unicodedata.normalize("NFKD", title)
    ascii_text = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    lowered = ascii_text.lower()
    alnum = re.sub(r"[^a-z0-9]+", " ", lowered)
    return re.sub(r"\s+", " ", alnum).strip()


def _parse_decision(raw: str | None) -> str:
    """Normalise les décisions issues d'ASReview ou d'un tableau de criblage.

    Retourne : "included", "excluded" ou "unscreened".
    """
    if raw is None:
        return "unscreened"
    val = str(raw).strip().lower()
    if val in {"", "none", "null", "na", "n/a", "nan", "unscreened", "pending"}:
        return "unscreened"
    if val in {"1", "1.0", "true", "yes", "oui", "include", "included", "inclus", "relevant"}:
        return "included"
    if val in {"0", "0.0", "false", "no", "non", "exclude", "excluded", "exclu", "irrelevant"}:
        return "excluded"
    return "unscreened"


def _parse_stage(raw: str | None) -> str:
    """Normalise l'étape du criblage : 'title_abstract' ou 'full_text'."""
    if not raw:
        return "title_abstract"
    val = raw.strip().lower()
    if val in {"full_text", "full-text", "fulltext", "texte_integral", "eligibility", "eligibilite"}:
        return "full_text"
    return "title_abstract"


@dataclass(slots=True)
class BibliographicRecord:
    """Enregistrement bibliographique normalisé."""

    record_id: str
    title: str
    authors: list[str] = field(default_factory=list)
    year: int | None = None
    doi: str = ""
    abstract: str = ""
    journal: str = ""
    source_file: str = ""
    source_format: str = ""
    # Décisions de criblage
    screening_decision: str = "unscreened"  # included | excluded | unscreened
    screening_stage: str = "title_abstract"  # title_abstract | full_text
    full_text_retrieved: bool = True
    eligibility_decision: str | None = None  # included | excluded | None
    exclusion_reason: str = ""
    asreview_rank: int | None = None
    dedup_key: str = ""
    duplicate_sources: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class PrismaCounts:
    """Comptes exacts conformes au diagramme de flux PRISMA 2020."""

    records_identified: int = 0
    records_identified_by_source: dict[str, int] = field(default_factory=dict)
    records_removed_duplicates: int = 0
    records_after_deduplication: int = 0
    records_unscreened: int = 0
    records_screened: int = 0
    records_excluded_screening: int = 0
    reports_sought_retrieval: int = 0
    reports_not_retrieved: int = 0
    reports_assessed_eligibility: int = 0
    reports_excluded_eligibility: int = 0
    eligibility_exclusion_reasons: dict[str, int] = field(default_factory=dict)
    studies_included: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class IngestionResult:
    """Résultat complet d'une ingestion : notices uniques, doublons et comptes PRISMA."""

    unique_records: list[BibliographicRecord]
    duplicate_records: list[BibliographicRecord]
    prisma_counts: PrismaCounts
    corpus_sha256: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "corpus_sha256": self.corpus_sha256,
            "prisma_counts": self.prisma_counts.to_dict(),
            "unique_records": [r.to_dict() for r in self.unique_records],
            "duplicate_records": [r.to_dict() for r in self.duplicate_records],
        }


def parse_ris(path: str | Path) -> list[BibliographicRecord]:
    """Lit un fichier bibliographique RIS (.ris) exporté de Zotero, PubMed ou PsycINFO."""
    file_path = Path(path)
    text = file_path.read_text(encoding="utf-8-sig")
    records: list[BibliographicRecord] = []

    current: dict[str, list[str]] = {}
    last_tag: str | None = None
    tag_pattern = re.compile(r"^([A-Z0-9]{2})\s{1,2}-\s?(.*)$")

    def flush_entry(entry: dict[str, list[str]], index: int) -> None:
        if not entry:
            return
        title = " ".join(entry.get("TI") or entry.get("T1") or [""]).strip()
        if not title:
            return
        authors = [a.strip() for a in (entry.get("AU", []) + entry.get("A1", [])) if a.strip()]
        year_raw = " ".join(entry.get("PY") or entry.get("Y1") or [""])
        year_match = re.search(r"(19|20)\d{2}", year_raw)
        year = int(year_match.group(0)) if year_match else None
        doi_raw = (entry.get("DO") or entry.get("DI") or [""])[0]
        abstract = " ".join(entry.get("AB") or entry.get("N2") or [""]).strip()
        journal = " ".join(entry.get("JO") or entry.get("JF") or entry.get("T2") or [""]).strip()
        rec_id = (entry.get("ID") or [f"{file_path.stem}_ris_{index + 1}"])[0].strip()

        records.append(
            BibliographicRecord(
                record_id=rec_id,
                title=title,
                authors=authors,
                year=year,
                doi=normalize_doi(doi_raw),
                abstract=abstract,
                journal=journal,
                source_file=file_path.name,
                source_format="ris",
            )
        )

    for line in text.splitlines():
        match = tag_pattern.match(line)
        if match:
            tag, value = match.group(1), match.group(2).strip()
            if tag == "ER":
                flush_entry(current, len(records))
                current = {}
                last_tag = None
            else:
                current.setdefault(tag, []).append(value)
                last_tag = tag
        elif last_tag and line.strip():
            current[last_tag][-1] = f"{current[last_tag][-1]} {line.strip()}".strip()

    if current:
        flush_entry(current, len(records))

    return records


def _strip_bib_braces(value: str) -> str:
    cleaned = value.strip().rstrip(",").strip()
    if (cleaned.startswith("{") and cleaned.endswith("}")) or (
        cleaned.startswith('"') and cleaned.endswith('"')
    ):
        cleaned = cleaned[1:-1]
    cleaned = cleaned.replace("{", "").replace("}", "")
    return re.sub(r"\s+", " ", cleaned).strip()


def parse_bibtex(path: str | Path) -> list[BibliographicRecord]:
    """Lit un fichier BibTeX (.bib) sans dépendance externe."""
    file_path = Path(path)
    text = file_path.read_text(encoding="utf-8-sig")
    records: list[BibliographicRecord] = []

    # Découpage par entrées @type{citekey, ...}
    entry_starts = [m.start() for m in re.finditer(r"@\w+\s*\{", text)]
    for idx, start in enumerate(entry_starts):
        end = entry_starts[idx + 1] if idx + 1 < len(entry_starts) else len(text)
        block = text[start:end].strip()

        header = re.match(r"@(\w+)\s*\{\s*([^,\s]+)\s*,", block)
        if not header:
            continue
        citekey = header.group(2).strip()
        body = block[header.end() :]
        # Retirer la dernière accolade fermante de l'entrée
        last_brace = body.rfind("}")
        if last_brace != -1:
            body = body[:last_brace]

        fields: dict[str, str] = {}
        # Analyse robuste clé = {valeur} ou clé = "valeur" ou clé = 2024
        pos = 0
        length = len(body)
        while pos < length:
            m_key = re.search(r"([a-zA-Z0-9_-]+)\s*=\s*", body[pos:])
            if not m_key:
                break
            key = m_key.group(1).lower()
            val_start = pos + m_key.end()
            if val_start >= length:
                break

            ch = body[val_start]
            if ch == "{":
                depth = 0
                i = val_start
                while i < length:
                    if body[i] == "{":
                        depth += 1
                    elif body[i] == "}":
                        depth -= 1
                        if depth == 0:
                            i += 1
                            break
                    i += 1
                raw_val = body[val_start:i]
                pos = i
            elif ch == '"':
                i = val_start + 1
                while i < length:
                    if body[i] == '"' and body[i - 1] != "\\":
                        i += 1
                        break
                    i += 1
                raw_val = body[val_start:i]
                pos = i
            else:
                m_plain = re.match(r"[^,\n\r}]+", body[val_start:])
                raw_val = m_plain.group(0) if m_plain else ""
                pos = val_start + len(raw_val)

            fields[key] = _strip_bib_braces(raw_val)

        title = fields.get("title", "")
        if not title:
            continue

        author_str = fields.get("author", "")
        authors = [a.strip() for a in re.split(r"\s+and\s+", author_str) if a.strip()] if author_str else []
        year_match = re.search(r"(19|20)\d{2}", fields.get("year", ""))
        year = int(year_match.group(0)) if year_match else None

        records.append(
            BibliographicRecord(
                record_id=citekey,
                title=title,
                authors=authors,
                year=year,
                doi=normalize_doi(fields.get("doi", "")),
                abstract=fields.get("abstract", ""),
                journal=fields.get("journal", fields.get("booktitle", "")),
                source_file=file_path.name,
                source_format="bib",
            )
        )

    return records


def parse_asreview_csv(path: str | Path) -> list[BibliographicRecord]:
    """Lit un export CSV d'ASReview LAB (ou un CSV de criblage compatible).

    Colonnes reconnues automatiquement (insensibles à la casse) :
    - identifiant : record_id, id, study_id
    - métadonnées : title, authors, year, doi, abstract, journal
    - décisions ASReview : included, final_included, asreview_labeled, decision
    - éligibilité texte intégral : full_text_retrieved, eligibility_decision,
      exclusion_reason, screening_stage
    """
    file_path = Path(path)
    records: list[BibliographicRecord] = []

    with file_path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames:
            return records

        for idx, row in enumerate(reader):
            lowered = {k.strip().lower(): (v.strip() if v is not None else "") for k, v in row.items() if k}
            title = lowered.get("title") or lowered.get("primary_title") or ""
            if not title:
                continue

            rec_id = (
                lowered.get("record_id")
                or lowered.get("study_id")
                or lowered.get("id")
                or f"{file_path.stem}_csv_{idx + 1}"
            )
            authors_raw = lowered.get("authors") or lowered.get("author") or ""
            authors = [a.strip() for a in re.split(r"[;|]", authors_raw) if a.strip()] if authors_raw else []
            year_match = re.search(r"(19|20)\d{2}", lowered.get("year", ""))
            year = int(year_match.group(0)) if year_match else None
            doi = normalize_doi(lowered.get("doi", ""))

            # Décision de criblage titre/résumé (ASReview utilise typiquement `included` ou `final_included`)
            decision_raw = (
                lowered.get("included")
                or lowered.get("final_included")
                or lowered.get("decision")
                or lowered.get("screening_decision")
            )
            screening_decision = _parse_decision(decision_raw)

            # Si `asreview_labeled` est présent et vaut 0/false, la notice n'est pas encore criblée
            labeled_flag = lowered.get("asreview_labeled") or lowered.get("exported_notes_labeled")
            if labeled_flag is not None and labeled_flag != "":
                if labeled_flag.lower() in {"0", "false", "no", "non"}:
                    screening_decision = "unscreened"

            stage = _parse_stage(lowered.get("screening_stage"))

            # Récupération texte intégral (optionnel)
            ft_raw = lowered.get("full_text_retrieved", "")
            full_text_retrieved = ft_raw.lower() not in {"0", "false", "no", "non"} if ft_raw else True

            # Décision d'éligibilité texte intégral (optionnelle)
            elig_raw = lowered.get("eligibility_decision") or lowered.get("full_text_decision")
            eligibility_decision: str | None = None
            if elig_raw:
                parsed_elig = _parse_decision(elig_raw)
                eligibility_decision = parsed_elig if parsed_elig != "unscreened" else None

            exclusion_reason = (
                lowered.get("exclusion_reason")
                or lowered.get("reason_excluded")
                or lowered.get("asreview_notes")
                or ""
            )

            rank_raw = lowered.get("asreview_ranking") or lowered.get("rank") or ""
            asreview_rank = int(rank_raw) if rank_raw.isdigit() else None

            records.append(
                BibliographicRecord(
                    record_id=rec_id,
                    title=title,
                    authors=authors,
                    year=year,
                    doi=doi,
                    abstract=lowered.get("abstract", ""),
                    journal=lowered.get("journal", ""),
                    source_file=file_path.name,
                    source_format="asreview_csv",
                    screening_decision=screening_decision,
                    screening_stage=stage,
                    full_text_retrieved=full_text_retrieved,
                    eligibility_decision=eligibility_decision,
                    exclusion_reason=exclusion_reason,
                    asreview_rank=asreview_rank,
                )
            )

    return records


def _dedup_keys(record: BibliographicRecord) -> tuple[str | None, str | None]:
    """Retourne les clés de dédoublonnage (doi_key, title_key)."""
    doi_key = f"doi:{record.doi}" if record.doi else None
    norm_title = normalize_title(record.title)
    title_key = f"title:{norm_title}" if norm_title else None
    return doi_key, title_key


def _merge_record_metadata(target: BibliographicRecord, incoming: BibliographicRecord) -> None:
    """Fusionne les métadonnées et décisions d'un doublon vers la notice canonique.

    Priorité donnée aux décisions explicites (ex. décision ASReview CSV venant enrichir
    une notice importée d'abord par RIS/BibTeX).
    """
    if not target.doi and incoming.doi:
        target.doi = incoming.doi
    if not target.abstract and incoming.abstract:
        target.abstract = incoming.abstract
    if not target.authors and incoming.authors:
        target.authors = list(incoming.authors)
    if target.year is None and incoming.year is not None:
        target.year = incoming.year
    if not target.journal and incoming.journal:
        target.journal = incoming.journal

    if target.screening_decision == "unscreened" and incoming.screening_decision != "unscreened":
        target.screening_decision = incoming.screening_decision
        target.screening_stage = incoming.screening_stage
    if target.eligibility_decision is None and incoming.eligibility_decision is not None:
        target.eligibility_decision = incoming.eligibility_decision
    if target.full_text_retrieved and not incoming.full_text_retrieved:
        target.full_text_retrieved = False
    if not target.exclusion_reason and incoming.exclusion_reason:
        target.exclusion_reason = incoming.exclusion_reason
    if target.asreview_rank is None and incoming.asreview_rank is not None:
        target.asreview_rank = incoming.asreview_rank

    target.duplicate_sources.append(f"{incoming.source_file}:{incoming.record_id}")


def compute_prisma_counts(
    unique_records: list[BibliographicRecord],
    total_identified: int,
    by_source: dict[str, int],
    duplicates_removed: int,
) -> PrismaCounts:
    """Calcule les comptes exacts PRISMA 2020 à partir des notices dédoublonnées."""
    counts = PrismaCounts(
        records_identified=total_identified,
        records_identified_by_source=dict(by_source),
        records_removed_duplicates=duplicates_removed,
        records_after_deduplication=len(unique_records),
    )

    reasons: dict[str, int] = {}

    for rec in unique_records:
        if rec.screening_decision == "unscreened":
            counts.records_unscreened += 1
            continue

        counts.records_screened += 1

        if rec.screening_decision == "excluded":
            counts.records_excluded_screening += 1
            continue

        # Retenu au criblage titre/résumé -> recherché pour texte intégral
        counts.reports_sought_retrieval += 1

        if not rec.full_text_retrieved:
            counts.reports_not_retrieved += 1
            continue

        counts.reports_assessed_eligibility += 1

        if rec.eligibility_decision == "excluded":
            counts.reports_excluded_eligibility += 1
            reason = rec.exclusion_reason.strip() or "Raison non précisée"
            reasons[reason] = reasons.get(reason, 0) + 1
        elif rec.eligibility_decision == "included" or rec.eligibility_decision is None:
            # Si aucune étape texte intégral distincte n'est encodée, les inclus ASReview
            # constituent les études incluses.
            counts.studies_included += 1

    counts.eligibility_exclusion_reasons = reasons
    return counts


def ingest_corpus(
    input_paths: list[str | Path],
    *,
    audit_logger: AuditLogger | None = None,
    output_json: str | Path | None = None,
) -> IngestionResult:
    """Ingère un ou plusieurs fichiers (.ris, .bib, .csv ASReview), dédoublonne et compte PRISMA."""
    all_raw: list[BibliographicRecord] = []
    by_source: dict[str, int] = {}

    for raw_path in input_paths:
        path = Path(raw_path)
        suffix = path.suffix.lower()
        if suffix == ".ris":
            parsed = parse_ris(path)
        elif suffix == ".bib":
            parsed = parse_bibtex(path)
        elif suffix == ".csv":
            parsed = parse_asreview_csv(path)
        else:
            raise ValueError(f"Format non pris en charge : {path.name} (attendu .ris, .bib ou .csv)")

        by_source[path.name] = by_source.get(path.name, 0) + len(parsed)
        all_raw.extend(parsed)

    unique_records: list[BibliographicRecord] = []
    duplicate_records: list[BibliographicRecord] = []
    doi_index: dict[str, BibliographicRecord] = {}
    title_index: dict[str, BibliographicRecord] = {}

    for rec in all_raw:
        doi_key, title_key = _dedup_keys(rec)
        existing: BibliographicRecord | None = None

        if doi_key and doi_key in doi_index:
            existing = doi_index[doi_key]
        elif title_key and title_key in title_index:
            existing = title_index[title_key]

        if existing is not None:
            rec.dedup_key = doi_key or title_key or ""
            _merge_record_metadata(existing, rec)
            # Enrichir les index si le doublon a apporté un DOI manquant
            if existing.doi:
                doi_index.setdefault(f"doi:{existing.doi}", existing)
            duplicate_records.append(rec)
        else:
            rec.dedup_key = doi_key or title_key or f"id:{rec.record_id}"
            unique_records.append(rec)
            if doi_key:
                doi_index[doi_key] = rec
            if title_key:
                title_index[title_key] = rec

    prisma_counts = compute_prisma_counts(
        unique_records=unique_records,
        total_identified=len(all_raw),
        by_source=by_source,
        duplicates_removed=len(duplicate_records),
    )

    canonical_payload = json.dumps(
        [r.to_dict() for r in unique_records],
        ensure_ascii=False,
        sort_keys=True,
    )
    corpus_hash = sha256_text(canonical_payload)

    result = IngestionResult(
        unique_records=unique_records,
        duplicate_records=duplicate_records,
        prisma_counts=prisma_counts,
        corpus_sha256=corpus_hash,
    )

    output_files: list[str | Path] = []
    if output_json is not None:
        out_path = Path(output_json)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(result.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
        output_files.append(out_path)

    if audit_logger is not None:
        audit_logger.record(
            step="ingestion",
            action="ingest_and_deduplicate_corpus",
            input_files=list(input_paths),
            output_files=output_files,
            extra_output_hashes={"corpus_normalized_json": corpus_hash},
            metadata={
                "records_identified": prisma_counts.records_identified,
                "records_removed_duplicates": prisma_counts.records_removed_duplicates,
                "records_after_deduplication": prisma_counts.records_after_deduplication,
                "studies_included": prisma_counts.studies_included,
            },
        )

    return result
