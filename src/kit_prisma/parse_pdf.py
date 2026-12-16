"""Parsing PDF ancré à la page (wrapper Docling + fallbacks pypdf / texte brut).

Extrait le texte et les tableaux page par page en préservant exactement les
numéros de page (1-indexés), condition indispensable à la traçabilité des
extractions scientifiques.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from kit_prisma.audit import AuditLogger, sha256_file


@dataclass(slots=True)
class ParsedTable:
    """Tableau structuré extrait d'une page précise."""

    page_number: int
    table_index: int
    headers: list[str]
    rows: list[list[str]]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class ParsedPage:
    """Contenu textuel et tabulaire d'une page unique (indexée à partir de 1)."""

    page_number: int
    text: str
    tables: list[ParsedTable] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "page_number": self.page_number,
            "text": self.text,
            "tables": [t.to_dict() for t in self.tables],
        }


@dataclass(slots=True)
class ParsedDocument:
    """Document scientifique découpé page par page avec empreinte SHA-256."""

    source_path: str
    source_sha256: str
    parser_backend: str
    pages: list[ParsedPage]

    @property
    def num_pages(self) -> int:
        return len(self.pages)

    def get_page(self, page_number: int) -> ParsedPage | None:
        for page in self.pages:
            if page.page_number == page_number:
                return page
        return None

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_path": self.source_path,
            "source_sha256": self.source_sha256,
            "parser_backend": self.parser_backend,
            "num_pages": self.num_pages,
            "pages": [p.to_dict() for p in self.pages],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ParsedDocument":
        pages = [
            ParsedPage(
                page_number=int(p["page_number"]),
                text=str(p["text"]),
                tables=[
                    ParsedTable(
                        page_number=int(t["page_number"]),
                        table_index=int(t["table_index"]),
                        headers=list(t.get("headers", [])),
                        rows=[list(r) for r in t.get("rows", [])],
                    )
                    for t in p.get("tables", [])
                ],
            )
            for p in data.get("pages", [])
        ]
        return cls(
            source_path=str(data["source_path"]),
            source_sha256=str(data["source_sha256"]),
            parser_backend=str(data.get("parser_backend", "unknown")),
            pages=pages,
        )


def _extract_markdown_tables(text: str, page_number: int) -> list[ParsedTable]:
    """Détecte les tableaux Markdown simples (| col1 | col2 |) dans une page texte."""
    lines = text.splitlines()
    tables: list[ParsedTable] = []
    idx = 0
    while idx < len(lines) - 1:
        line = lines[idx].strip()
        next_line = lines[idx + 1].strip()
        if line.startswith("|") and line.endswith("|") and re.match(r"^\|[\s:\-|]+\|$", next_line):
            headers = [cell.strip() for cell in line.strip("|").split("|")]
            rows: list[list[str]] = []
            idx += 2
            while idx < len(lines):
                row_line = lines[idx].strip()
                if row_line.startswith("|") and row_line.endswith("|"):
                    rows.append([cell.strip() for cell in row_line.strip("|").split("|")])
                    idx += 1
                else:
                    break
            tables.append(
                ParsedTable(
                    page_number=page_number,
                    table_index=len(tables) + 1,
                    headers=headers,
                    rows=rows,
                )
            )
        else:
            idx += 1
    return tables


def _parse_with_docling(path: Path) -> list[ParsedPage]:
    """Parse un PDF avec Docling en conservant les numéros de page exacts."""
    from docling.document_converter import DocumentConverter  # type: ignore[import-not-found]

    converter = DocumentConverter()
    conv_result = converter.convert(str(path))
    doc = conv_result.document

    page_texts: dict[int, list[str]] = {}
    page_tables: dict[int, list[ParsedTable]] = {}

    # Extraction des éléments textuels ancrés par provenance (`prov[].page_no`)
    for item, _level in doc.iterate_items():
        prov = getattr(item, "prov", None) or []
        page_no = int(prov[0].page_no) if prov and hasattr(prov[0], "page_no") else 1
        text = getattr(item, "text", None)
        if text:
            page_texts.setdefault(page_no, []).append(str(text))

    # Extraction des tableaux avec provenance de page
    for tbl_idx, table in enumerate(getattr(doc, "tables", []) or []):
        prov = getattr(table, "prov", None) or []
        page_no = int(prov[0].page_no) if prov and hasattr(prov[0], "page_no") else 1
        headers: list[str] = []
        rows: list[list[str]] = []
        if hasattr(table, "export_to_dataframe"):
            df = table.export_to_dataframe()
            headers = [str(c) for c in df.columns.tolist()]
            rows = [[str(v) for v in row] for row in df.values.tolist()]
        page_tables.setdefault(page_no, []).append(
            ParsedTable(
                page_number=page_no,
                table_index=tbl_idx + 1,
                headers=headers,
                rows=rows,
            )
        )

    all_pages = sorted(set(page_texts.keys()) | set(page_tables.keys())) or [1]
    return [
        ParsedPage(
            page_number=p,
            text="\n".join(page_texts.get(p, [])).strip(),
            tables=page_tables.get(p, []),
        )
        for p in all_pages
    ]


def _parse_with_pypdf(path: Path) -> list[ParsedPage]:
    """Fallback léger avec pypdf pour extraction PDF page par page."""
    from pypdf import PdfReader  # type: ignore[import-not-found]

    reader = PdfReader(str(path))
    pages: list[ParsedPage] = []
    for idx, page in enumerate(reader.pages, start=1):
        text = (page.extract_text() or "").strip()
        tables = _extract_markdown_tables(text, idx)
        pages.append(ParsedPage(page_number=idx, text=text, tables=tables))
    return pages


def _parse_plaintext_pages(path: Path) -> list[ParsedPage]:
    """Fallback texte brut hors ligne (.txt, .md ou flux texte paginé).

    Prend en charge :
    - les marqueurs explicites `--- PAGE N ---` ou `[PAGE N]` ;
    - les sauts de page ASCII (`\\f`).
    """
    raw = path.read_text(encoding="utf-8-sig", errors="replace")
    marker_pattern = re.compile(r"(?im)^(?:---\s*PAGE\s+(\d+)\s*---|\[PAGE\s+(\d+)\])\s*$")
    matches = list(marker_pattern.finditer(raw))

    pages: list[ParsedPage] = []
    if matches:
        for i, match in enumerate(matches):
            page_no = int(match.group(1) or match.group(2))
            start = match.end()
            end = matches[i + 1].start() if i + 1 < len(matches) else len(raw)
            content = raw[start:end].strip()
            pages.append(
                ParsedPage(
                    page_number=page_no,
                    text=content,
                    tables=_extract_markdown_tables(content, page_no),
                )
            )
        return pages

    chunks = raw.split("\f")
    for idx, chunk in enumerate(chunks, start=1):
        content = chunk.strip()
        if not content and len(chunks) > 1:
            continue
        pages.append(
            ParsedPage(
                page_number=idx,
                text=content,
                tables=_extract_markdown_tables(content, idx),
            )
        )

    if not pages:
        pages.append(ParsedPage(page_number=1, text="", tables=[]))
    return pages


def parse_document(
    path: str | Path,
    *,
    backend: str = "auto",
    output_json: str | Path | None = None,
    audit_logger: AuditLogger | None = None,
) -> ParsedDocument:
    """Parse un document scientifique (PDF ou texte) en conservant l'ancrage page par page.

    Paramètres :
    - backend : 'auto' (Docling -> pypdf -> plaintext), 'docling', 'pypdf' ou 'plaintext'.
    """
    file_path = Path(path)
    if not file_path.exists():
        raise FileNotFoundError(f"Fichier introuvable : {file_path}")

    file_hash = sha256_file(file_path)
    is_pdf = file_path.suffix.lower() == ".pdf"

    chosen_backend = backend
    pages: list[ParsedPage]

    if backend == "plaintext" or (backend == "auto" and not is_pdf):
        chosen_backend = "plaintext"
        pages = _parse_plaintext_pages(file_path)
    elif backend == "docling":
        pages = _parse_with_docling(file_path)
    elif backend == "pypdf":
        pages = _parse_with_pypdf(file_path)
    elif backend == "auto":
        # Chaîne de fallback reproductible : Docling -> pypdf -> plaintext
        try:
            pages = _parse_with_docling(file_path)
            chosen_backend = "docling"
        except Exception:
            try:
                pages = _parse_with_pypdf(file_path)
                chosen_backend = "pypdf"
            except Exception:
                pages = _parse_plaintext_pages(file_path)
                chosen_backend = "plaintext"
    else:
        raise ValueError(f"Backend de parsing inconnu : {backend}")

    parsed = ParsedDocument(
        source_path=str(file_path),
        source_sha256=file_hash,
        parser_backend=chosen_backend,
        pages=pages,
    )

    output_files: list[str | Path] = []
    if output_json is not None:
        out_path = Path(output_json)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(parsed.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
        output_files.append(out_path)

    if audit_logger is not None:
        audit_logger.record(
            step="parsing",
            action="parse_document_page_anchored",
            input_files=[file_path],
            output_files=output_files,
            metadata={
                "parser_backend": chosen_backend,
                "num_pages": parsed.num_pages,
                "tables_detected": sum(len(p.tables) for p in parsed.pages),
            },
        )

    return parsed


def _normalize_whitespace(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().lower()


def verify_citation_anchor(doc: ParsedDocument, quote: str, page_number: int) -> bool:
    """Vérifie qu'une citation exacte figure bel et bien sur la page annoncée."""
    if not quote or page_number < 1:
        return False
    page = doc.get_page(page_number)
    if page is None:
        return False

    norm_quote = _normalize_whitespace(quote)
    if not norm_quote:
        return False

    # Vérifier dans le texte de la page ou dans ses tableaux sérialisés
    if norm_quote in _normalize_whitespace(page.text):
        return True

    for table in page.tables:
        flat_table = " ".join(table.headers + [cell for row in table.rows for cell in row])
        if norm_quote in _normalize_whitespace(flat_table):
            return True

    return False


def locate_quote_page(doc: ParsedDocument, quote: str) -> int | None:
    """Recherche le premier numéro de page contenant la citation donnée."""
    for page in doc.pages:
        if verify_citation_anchor(doc, quote, page.page_number):
            return page.page_number
    return None
