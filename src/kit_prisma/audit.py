"""Journal d'audit méthodologique JSONL avec empreintes SHA-256.

Assure la traçabilité complète de chaque étape d'une revue systématique PRISMA :
- empreintes SHA-256 des corpus et fichiers d'entrée/sortie ;
- version du modèle local (ex. Ollama) et version du gabarit de prompt ;
- horodatage UTC ISO-8601 et identifiant de l'opérateur ou du module.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def utc_now_iso() -> str:
    """Retourne l'horodatage courant en UTC au format ISO-8601."""
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def sha256_bytes(data: bytes) -> str:
    """Calcule le hash SHA-256 hexadécimal d'un tampon d'octets."""
    return hashlib.sha256(data).hexdigest()


def sha256_text(text: str) -> str:
    """Calcule le hash SHA-256 hexadécimal d'une chaîne UTF-8."""
    return sha256_bytes(text.encode("utf-8"))


def sha256_file(path: str | Path) -> str:
    """Calcule le hash SHA-256 d'un fichier par lecture en blocs."""
    file_path = Path(path)
    digest = hashlib.sha256()
    with file_path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


@dataclass(slots=True)
class AuditEntry:
    """Entrée immuable du journal d'audit méthodologique."""

    timestamp: str
    step: str
    action: str
    actor: str = "kit-prisma"
    model: str | None = None
    prompt_version: str | None = None
    schema_version: str | None = None
    input_hashes: dict[str, str] = field(default_factory=dict)
    output_hashes: dict[str, str] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class AuditLogger:
    """Écrivain JSONL append-only pour la piste d'audit PRISMA."""

    def __init__(self, log_path: str | Path) -> None:
        self.log_path = Path(log_path)

    def record(
        self,
        *,
        step: str,
        action: str,
        actor: str = "kit-prisma",
        model: str | None = None,
        prompt_version: str | None = None,
        schema_version: str | None = None,
        input_files: list[str | Path] | None = None,
        output_files: list[str | Path] | None = None,
        extra_input_hashes: dict[str, str] | None = None,
        extra_output_hashes: dict[str, str] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> AuditEntry:
        """Enregistre une nouvelle ligne JSONL dans le journal d'audit."""
        in_hashes: dict[str, str] = {}
        if input_files:
            for item in input_files:
                p = Path(item)
                if p.exists() and p.is_file():
                    in_hashes[str(p)] = sha256_file(p)
        if extra_input_hashes:
            in_hashes.update(extra_input_hashes)

        out_hashes: dict[str, str] = {}
        if output_files:
            for item in output_files:
                p = Path(item)
                if p.exists() and p.is_file():
                    out_hashes[str(p)] = sha256_file(p)
        if extra_output_hashes:
            out_hashes.update(extra_output_hashes)

        entry = AuditEntry(
            timestamp=utc_now_iso(),
            step=step,
            action=action,
            actor=actor,
            model=model,
            prompt_version=prompt_version,
            schema_version=schema_version,
            input_hashes=in_hashes,
            output_hashes=out_hashes,
            metadata=metadata or {},
        )

        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        with self.log_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry.to_dict(), ensure_ascii=False) + "\n")

        return entry

    def read_entries(self) -> list[dict[str, Any]]:
        """Lit toutes les entrées du journal JSONL."""
        if not self.log_path.exists():
            return []
        entries: list[dict[str, Any]] = []
        with self.log_path.open("r", encoding="utf-8") as handle:
            for line in handle:
                stripped = line.strip()
                if stripped:
                    entries.append(json.loads(stripped))
        return entries
