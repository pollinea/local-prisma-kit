"""Extraction structurée locale vérifiable (Ollama + mode --mock hors ligne).

Principes méthodologiques non négociables :
1. Chaque champ extrait doit comporter une citation textuelle exacte (`quote`)
   et un numéro de page entier >= 1 (`page`).
2. Toute extraction produite par le modèle porte automatiquement le statut
   `a_verifier` jusqu'à validation explicite par un évaluateur humain.
3. Aucune donnée ne quitte le poste local : les appels LLM visent un serveur
   Ollama local configurable (ou le mode `--mock` déterministe pour les tests).
"""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from kit_prisma.audit import AuditLogger, sha256_text, utc_now_iso
from kit_prisma.parse_pdf import ParsedDocument, verify_citation_anchor

VALID_STATUSES = {"a_verifier", "valide", "rejete"}
DEFAULT_SCHEMA_PATH = Path(__file__).resolve().parents[2] / "schemas" / "psychologie_sante.json"


class CitationAnchorError(ValueError):
    """Levée lorsqu'un champ extrait ne possède pas de citation exacte ou de numéro de page valide."""


@dataclass(slots=True)
class SchemaFieldSpec:
    """Spécification d'un champ dans le schéma d'extraction."""

    name: str
    label: str
    type: str
    required: bool = True
    description: str = ""
    allowed_values: list[str] | None = None
    min_value: float | None = None


@dataclass(slots=True)
class ExtractionSchema:
    """Schéma d'extraction configurable chargé depuis un fichier JSON."""

    schema_id: str
    version: str
    title: str
    description: str
    fields: list[SchemaFieldSpec]
    require_citation_and_page: bool = True
    default_status: str = "a_verifier"

    @classmethod
    def from_json_file(cls, path: str | Path) -> "ExtractionSchema":
        schema_path = Path(path)
        raw = json.loads(schema_path.read_text(encoding="utf-8"))
        specs = [
            SchemaFieldSpec(
                name=f["name"],
                label=f.get("label", f["name"]),
                type=f.get("type", "string"),
                required=bool(f.get("required", True)),
                description=f.get("description", ""),
                allowed_values=f.get("allowed_values"),
                min_value=f.get("min"),
            )
            for f in raw.get("fields", [])
        ]
        return cls(
            schema_id=raw.get("schema_id", schema_path.stem),
            version=raw.get("version", "1.0.0"),
            title=raw.get("title", schema_path.stem),
            description=raw.get("description", ""),
            fields=specs,
            require_citation_and_page=bool(raw.get("require_citation_and_page", True)),
            default_status=str(raw.get("default_status", "a_verifier")),
        )

    def field_names(self) -> list[str]:
        return [f.name for f in self.fields]

    def required_field_names(self) -> list[str]:
        return [f.name for f in self.fields if f.required]


@dataclass(slots=True)
class ExtractedField:
    """Valeur extraite obligatoirement ancrée à une citation exacte et une page."""

    field_name: str
    value: Any
    quote: str
    page: int
    verified_anchor: bool = False
    confidence: float | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.quote, str) or not self.quote.strip():
            raise CitationAnchorError(
                f"Le champ '{self.field_name}' doit comporter une citation exacte non vide (`quote`)."
            )
        if not isinstance(self.page, int) or isinstance(self.page, bool) or self.page < 1:
            raise CitationAnchorError(
                f"Le champ '{self.field_name}' doit comporter un numéro de page entier >= 1 (`page`)."
            )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ExtractedField":
        return cls(
            field_name=str(data["field_name"]),
            value=data.get("value"),
            quote=str(data.get("quote", "")),
            page=int(data["page"]) if data.get("page") is not None else 0,
            verified_anchor=bool(data.get("verified_anchor", False)),
            confidence=float(data["confidence"]) if data.get("confidence") is not None else None,
        )


@dataclass(slots=True)
class StudyExtraction:
    """Extraction structurée complète d'une étude avec statut de validation humaine."""

    study_id: str
    source_path: str
    source_sha256: str
    schema_id: str
    schema_version: str
    model: str
    prompt_version: str
    fields: dict[str, ExtractedField] = field(default_factory=dict)
    status: str = "a_verifier"
    extracted_at: str = field(default_factory=utc_now_iso)
    validated_by: str | None = None
    validated_at: str | None = None
    validation_notes: str = ""

    def __post_init__(self) -> None:
        if self.status not in VALID_STATUSES:
            raise ValueError(f"Statut invalide '{self.status}'. Attendu : {sorted(VALID_STATUSES)}")

    def get_value(self, field_name: str, default: Any = None) -> Any:
        item = self.fields.get(field_name)
        return item.value if item is not None else default

    def to_dict(self) -> dict[str, Any]:
        return {
            "study_id": self.study_id,
            "source_path": self.source_path,
            "source_sha256": self.source_sha256,
            "schema_id": self.schema_id,
            "schema_version": self.schema_version,
            "model": self.model,
            "prompt_version": self.prompt_version,
            "status": self.status,
            "extracted_at": self.extracted_at,
            "validated_by": self.validated_by,
            "validated_at": self.validated_at,
            "validation_notes": self.validation_notes,
            "fields": {k: v.to_dict() for k, v in self.fields.items()},
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "StudyExtraction":
        raw_fields = data.get("fields", {})
        parsed_fields = {
            name: ExtractedField.from_dict({**payload, "field_name": payload.get("field_name", name)})
            for name, payload in raw_fields.items()
        }
        return cls(
            study_id=str(data["study_id"]),
            source_path=str(data.get("source_path", "")),
            source_sha256=str(data.get("source_sha256", "")),
            schema_id=str(data.get("schema_id", "")),
            schema_version=str(data.get("schema_version", "")),
            model=str(data.get("model", "")),
            prompt_version=str(data.get("prompt_version", "")),
            fields=parsed_fields,
            status=str(data.get("status", "a_verifier")),
            extracted_at=str(data.get("extracted_at", utc_now_iso())),
            validated_by=data.get("validated_by"),
            validated_at=data.get("validated_at"),
            validation_notes=str(data.get("validation_notes", "")),
        )


def _build_extraction_prompt(doc: ParsedDocument, schema: ExtractionSchema) -> str:
    """Construit le prompt structuré avec ancrage explicite par numéro de page."""
    fields_desc = "\n".join(
        f"- {f.name} ({f.type}, {'obligatoire' if f.required else 'optionnel'}): {f.description}"
        for f in schema.fields
    )
    pages_block = "\n\n".join(
        f"[PAGE {p.page_number}]\n{p.text}" for p in doc.pages
    )
    return (
        "Tu es un assistant d'extraction scientifique rigoureux pour revue systématique PRISMA.\n"
        "Extrais UNIQUEMENT les informations explicitement présentes dans le document ci-dessous.\n"
        "RÈGLE STRICTE : pour chaque champ, tu DOIS fournir un objet JSON contenant :\n"
        '  {"value": <valeur>, "quote": "<citation exacte mot pour mot>", "page": <entier >= 1>}\n'
        "Ne devine jamais une donnée absente. Réponds UNIQUEMENT par un objet JSON valide.\n\n"
        f"Schéma ({schema.schema_id} v{schema.version}) :\n{fields_desc}\n\n"
        f"Document paginé :\n{pages_block}"
    )


def _call_ollama(
    prompt: str,
    *,
    base_url: str,
    model: str,
    timeout_seconds: int = 120,
) -> dict[str, Any]:
    """Appelle l'API locale Ollama (/api/chat) en JSON strict (httpx si présent, sinon urllib)."""
    endpoint = f"{base_url.rstrip('/')}/api/chat"
    payload = {
        "model": model,
        "stream": False,
        "format": "json",
        "options": {"temperature": 0.0},
        "messages": [
            {
                "role": "system",
                "content": "Tu extrais des données scientifiques en JSON strict avec citation exacte et page.",
            },
            {"role": "user", "content": prompt},
        ],
    }

    raw_response: dict[str, Any]
    try:
        import httpx  # type: ignore[import-not-found]

        with httpx.Client(timeout=timeout_seconds) as client:
            resp = client.post(endpoint, json=payload)
            resp.raise_for_status()
            raw_response = resp.json()
    except ImportError:
        req = urllib.request.Request(
            endpoint,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout_seconds) as resp:
                raw_response = json.loads(resp.read().decode("utf-8"))
        except urllib.error.URLError as exc:
            raise ConnectionError(
                f"Impossible de joindre Ollama sur {endpoint}. "
                "Vérifiez que le service local Ollama est démarré ou utilisez --mock."
            ) from exc

    content = raw_response.get("message", {}).get("content", "")
    if not content:
        raise ValueError("Réponse Ollama vide ou sans champ 'message.content'.")
    return json.loads(content)


def _find_line_matching(doc: ParsedDocument, pattern: str, flags: int = re.IGNORECASE) -> tuple[re.Match[str], str, int] | None:
    """Cherche un motif dans le document page par page et retourne (match, ligne_exacte, page)."""
    regex = re.compile(pattern, flags)
    for page in doc.pages:
        for line in page.text.splitlines():
            clean_line = line.strip()
            if not clean_line:
                continue
            m = regex.search(clean_line)
            if m:
                return m, clean_line, page.page_number
    return None


def _mock_extract_fields(doc: ParsedDocument, schema: ExtractionSchema) -> dict[str, dict[str, Any]]:
    """Extraction déterministe hors ligne (`--mock`) avec vraies citations et vrais numéros de page."""
    first_page = doc.pages[0] if doc.pages else None
    fallback_page = first_page.page_number if first_page else 1
    fallback_quote = (
        next((ln.strip() for ln in first_page.text.splitlines() if ln.strip()), "Extrait non spécifié")
        if first_page
        else "Extrait non spécifié"
    )

    extracted: dict[str, dict[str, Any]] = {}

    # 1. author_year
    m_author = _find_line_matching(
        doc,
        r"([A-ZÀ-Ý][a-zà-ÿ\-]+(?:\s+et\s+al\.?)?,?\s*\(?(?:19|20)\d{2}\)?)",
        flags=0,
    )
    if m_author:
        match, quote, page = m_author
        val = re.sub(r"[()]", "", match.group(1)).strip()
        extracted["author_year"] = {"value": val, "quote": quote, "page": page}
    else:
        extracted["author_year"] = {"value": "Auteur inconnu, 2024", "quote": fallback_quote, "page": fallback_page}

    # 2. country
    m_country = _find_line_matching(
        doc,
        r"\b(Canada|Québec|France|Suisse|Belgique|États-Unis|United States|UK|Royaume-Uni|Allemagne|Australie)\b",
    )
    if m_country:
        match, quote, page = m_country
        country = "Canada" if match.group(1).lower() == "québec" else match.group(1)
        extracted["country"] = {"value": country, "quote": quote, "page": page}
    else:
        extracted["country"] = {"value": "Non précisé", "quote": fallback_quote, "page": fallback_page}

    # 3. study_design
    design_patterns = [
        (r"\b(essai\s+contrôlé\s+randomisé|randomized\s+controlled\s+trial|ECR|RCT)\b", "ECR"),
        (r"\b(quasi[- ]expérimental|quasi[- ]experimental)\b", "quasi-experimental"),
        (r"\b(cohorte|cohort)\b", "cohorte"),
        (r"\b(cas[- ]témoins|case[- ]control)\b", "cas-temoins"),
        (r"\b(transversal|cross[- ]sectional)\b", "transversal"),
    ]
    for pat, label in design_patterns:
        found = _find_line_matching(doc, pat)
        if found:
            _, quote, page = found
            extracted["study_design"] = {"value": label, "quote": quote, "page": page}
            break
    else:
        extracted["study_design"] = {"value": "autre", "quote": fallback_quote, "page": fallback_page}

    # 4. n_total
    m_ntot = _find_line_matching(doc, r"\bN\s*=\s*(\d+)")
    if not m_ntot:
        m_ntot = _find_line_matching(doc, r"(\d+)\s+participants?\b")
    if m_ntot:
        match, quote, page = m_ntot
        extracted["n_total"] = {"value": int(match.group(1)), "quote": quote, "page": page}
    else:
        extracted["n_total"] = {"value": 1, "quote": fallback_quote, "page": fallback_page}

    # 5. n_intervention
    m_nint = _find_line_matching(
        doc,
        r"(?:intervention|expérimental|experimental|traitement)[^0-9]{0,25}(?:n\s*=\s*)?(\d+)",
    )
    if m_nint:
        match, quote, page = m_nint
        extracted["n_intervention"] = {"value": int(match.group(1)), "quote": quote, "page": page}

    # 6. n_control
    m_nctrl = _find_line_matching(
        doc,
        r"(?:contrôle|control|témoin|liste d'attente|waitlist)[^0-9]{0,25}(?:n\s*=\s*)?(\d+)",
    )
    if m_nctrl:
        match, quote, page = m_nctrl
        extracted["n_control"] = {"value": int(match.group(1)), "quote": quote, "page": page}

    # 7. instruments
    known_scales = ["GAD-7", "PHQ-9", "BDI-II", "PSS-10", "STAI", "HADS", "PCL-5", "WHO-5", "ISI", "PANAS"]
    found_scales: list[str] = []
    scale_quote = fallback_quote
    scale_page = fallback_page
    for page in doc.pages:
        for line in page.text.splitlines():
            hits = [s for s in known_scales if re.search(rf"\b{re.escape(s)}\b", line, re.IGNORECASE)]
            if hits:
                for h in hits:
                    if h not in found_scales:
                        found_scales.append(h)
                if scale_quote == fallback_quote:
                    scale_quote = line.strip()
                    scale_page = page.page_number
    extracted["instruments"] = {
        "value": found_scales or ["Échelle non spécifiée"],
        "quote": scale_quote,
        "page": scale_page,
    }

    # 8. effect_size & effect_size_se
    m_es = _find_line_matching(
        doc,
        r"(?:Hedges'?\s*g|Cohen'?\s*s?\s*d|\bg\b|\bd\b)\s*=\s*([-+]?\d+(?:[.,]\d+)?)",
    )
    if m_es:
        match, quote, page = m_es
        es_val = float(match.group(1).replace(",", "."))
        extracted["effect_size"] = {"value": es_val, "quote": quote, "page": page}

    m_se = _find_line_matching(
        doc,
        r"(?:SE|ET|erreur[- ]type)\s*=\s*(\d+(?:[.,]\d+)?)",
    )
    if m_se:
        match, quote, page = m_se
        se_val = float(match.group(1).replace(",", "."))
        extracted["effect_size_se"] = {"value": se_val, "quote": quote, "page": page}

    # 9. main_results
    m_res = _find_line_matching(
        doc,
        r"(réduction significative|amélioration significative|significant reduction|significant improvement|p\s*<\s*0[.,]0\d)",
    )
    if m_res:
        _, quote, page = m_res
        extracted["main_results"] = {"value": quote, "quote": quote, "page": page}
    else:
        extracted["main_results"] = {"value": fallback_quote, "quote": fallback_quote, "page": fallback_page}

    # Filtrer pour ne conserver que les champs déclarés dans le schéma
    allowed = set(schema.field_names())
    return {k: v for k, v in extracted.items() if k in allowed}


def extract_study(
    doc: ParsedDocument,
    schema: ExtractionSchema,
    *,
    study_id: str,
    mock: bool = False,
    ollama_base_url: str | None = None,
    ollama_model: str | None = None,
    prompt_version: str | None = None,
    verify_anchors: bool = True,
    strict_anchors: bool = True,
    audit_logger: AuditLogger | None = None,
    output_json: str | Path | None = None,
) -> StudyExtraction:
    """Exécute l'extraction structurée ancrée à la page pour un document parsé.

    Le statut retourné est TOUJOURS `a_verifier` tant qu'un humain n'a pas appelé
    `validate_extraction`.
    """
    resolved_url = ollama_base_url or os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
    resolved_model = "mock-deterministic-v1" if mock else (ollama_model or os.getenv("OLLAMA_MODEL", "qwen2.5:14b-instruct"))
    resolved_prompt_ver = prompt_version or os.getenv("KIT_PRISMA_PROMPT_VERSION", "v1.0.0")

    prompt_text = _build_extraction_prompt(doc, schema)

    if mock:
        raw_fields = _mock_extract_fields(doc, schema)
    else:
        raw_fields = _call_ollama(prompt_text, base_url=resolved_url, model=resolved_model)

    extracted_fields: dict[str, ExtractedField] = {}
    for spec in schema.fields:
        if spec.name not in raw_fields:
            if spec.required:
                raise CitationAnchorError(
                    f"Champ obligatoire manquant dans l'extraction : '{spec.name}'."
                )
            continue

        entry = raw_fields[spec.name]
        if not isinstance(entry, dict):
            raise CitationAnchorError(
                f"Le champ '{spec.name}' doit être un objet {{value, quote, page}}."
            )

        quote = entry.get("quote", "")
        page_raw = entry.get("page")
        page = int(page_raw) if isinstance(page_raw, (int, str)) and str(page_raw).isdigit() else 0

        field_obj = ExtractedField(
            field_name=spec.name,
            value=entry.get("value"),
            quote=str(quote),
            page=page,
            confidence=entry.get("confidence"),
        )

        if verify_anchors:
            anchored = verify_citation_anchor(doc, field_obj.quote, field_obj.page)
            field_obj.verified_anchor = anchored
            if strict_anchors and not anchored:
                raise CitationAnchorError(
                    f"Ancrage introuvable pour '{spec.name}' à la page {field_obj.page} : "
                    f"citation absente du texte source."
                )

        extracted_fields[spec.name] = field_obj

    extraction = StudyExtraction(
        study_id=study_id,
        source_path=doc.source_path,
        source_sha256=doc.source_sha256,
        schema_id=schema.schema_id,
        schema_version=schema.version,
        model=resolved_model,
        prompt_version=resolved_prompt_ver,
        fields=extracted_fields,
        status="a_verifier",  # Toujours `a_verifier` avant revue humaine
    )

    output_files: list[str | Path] = []
    if output_json is not None:
        out_path = Path(output_json)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(extraction.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
        output_files.append(out_path)

    if audit_logger is not None:
        audit_logger.record(
            step="extraction",
            action="extract_study_mock" if mock else "extract_study_ollama",
            model=resolved_model,
            prompt_version=resolved_prompt_ver,
            schema_version=f"{schema.schema_id}@{schema.version}",
            extra_input_hashes={
                "source_document_sha256": doc.source_sha256,
                "prompt_sha256": sha256_text(prompt_text),
            },
            output_files=output_files,
            metadata={
                "study_id": study_id,
                "status": extraction.status,
                "fields_extracted": sorted(extracted_fields.keys()),
                "all_anchors_verified": all(f.verified_anchor for f in extracted_fields.values()),
            },
        )

    return extraction


def validate_extraction(
    extraction: StudyExtraction,
    *,
    reviewer: str,
    decision: str = "valide",
    notes: str = "",
    audit_logger: AuditLogger | None = None,
    output_json: str | Path | None = None,
) -> StudyExtraction:
    """Valide (ou rejette) explicitement une extraction après vérification humaine."""
    if not reviewer or not reviewer.strip():
        raise ValueError("Le nom ou l'identifiant du vérificateur humain (`reviewer`) est obligatoire.")
    if decision not in {"valide", "rejete"}:
        raise ValueError("La décision de validation doit être 'valide' ou 'rejete'.")

    if decision == "valide":
        for name, item in extraction.fields.items():
            if not item.quote.strip() or item.page < 1:
                raise CitationAnchorError(
                    f"Impossible de valider '{extraction.study_id}' : citation ou page manquante pour '{name}'."
                )

    extraction.status = decision
    extraction.validated_by = reviewer.strip()
    extraction.validated_at = utc_now_iso()
    extraction.validation_notes = notes.strip()

    output_files: list[str | Path] = []
    if output_json is not None:
        out_path = Path(output_json)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(extraction.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
        output_files.append(out_path)

    if audit_logger is not None:
        audit_logger.record(
            step="validation",
            action=f"human_{decision}",
            actor=extraction.validated_by,
            model=extraction.model,
            prompt_version=extraction.prompt_version,
            schema_version=f"{extraction.schema_id}@{extraction.schema_version}",
            output_files=output_files,
            metadata={
                "study_id": extraction.study_id,
                "status": extraction.status,
                "notes": extraction.validation_notes,
            },
        )

    return extraction
