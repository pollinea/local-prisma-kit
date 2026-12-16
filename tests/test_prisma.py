"""Tests unitaires hors ligne — Kit Revues systématiques & PRISMA local.

Vérifie :
1. Lecture et dédoublonnage multi-formats (.ris, .bib, CSV ASReview) par DOI et titre normalisé ;
2. Exactitude des comptes du diagramme de flux PRISMA 2020 ;
3. Parsing ancré à la page (texte + tableaux Markdown) et vérification d'ancrage ;
4. Extraction en mode `--mock` avec citation exacte + page obligatoire et statut `a_verifier` ;
5. Refus d'un champ sans citation ou sans numéro de page valide (`CitationAnchorError`) ;
6. Calcul exact du Kappa de Cohen sur cas analytiques connus + rapport des désaccords ;
7. Blocage strict de l'export `metafor` tant qu'une étude reste `a_verifier` ;
8. Génération du CSV propre, du script R `analyse_metafor.R` et des résumés PRISMA 2020 ;
9. Journal d'audit méthodologique JSONL avec empreintes SHA-256, versions modèles/prompts et UTC.
"""

from __future__ import annotations

import csv
import json
import sys
import tempfile
import unittest
from pathlib import Path

# Assure la résolution du package `src/kit_prisma` même sans installation préalable
ROOT_DIR = Path(__file__).resolve().parents[1]
SRC_DIR = ROOT_DIR / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from kit_prisma.audit import AuditLogger, sha256_file  # noqa: E402
from kit_prisma.cli import main as cli_main  # noqa: E402
from kit_prisma.export_metafor import (  # noqa: E402
    UnvalidatedStudyError,
    export_metafor_bundle,
)
from kit_prisma.extract_schema import (  # noqa: E402
    CitationAnchorError,
    ExtractedField,
    ExtractionSchema,
    extract_study,
    validate_extraction,
)
from kit_prisma.ingest_asreview import ingest_corpus  # noqa: E402
from kit_prisma.inter_rater import compute_cohen_kappa, evaluate_inter_rater  # noqa: E402
from kit_prisma.parse_pdf import parse_document, verify_citation_anchor  # noqa: E402

SCHEMA_PATH = ROOT_DIR / "schemas" / "psychologie_sante.json"


class TestKitPrismaLocal(unittest.TestCase):
    """Suite de tests de bout en bout (100 % hors ligne)."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmp.name)
        self.audit_path = self.tmp_path / "audit_log.jsonl"
        self.audit = AuditLogger(self.audit_path)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _create_sample_corpus_files(self) -> tuple[Path, Path, Path]:
        """Crée un petit corpus réaliste (.ris, .bib, .csv ASReview) avec doublons contrôlés."""
        ris_file = self.tmp_path / "pubmed.ris"
        ris_file.write_text(
            "\n".join(
                [
                    "TY  - JOUR",
                    "ID  - pub_1",
                    "TI  - Thérapie cognitivo-comportementale pour l'anxiété généralisée : essai randomisé",
                    "AU  - Tremblay, Marc",
                    "AU  - Gagnon, Sophie",
                    "PY  - 2024",
                    "DO  - https://doi.org/10.1000/tcc.2024.001",
                    "JO  - Revue Canadienne de Psychologie",
                    "ER  - ",
                    "",
                    "TY  - JOUR",
                    "ID  - pub_2",
                    "TI  - Pleine conscience en milieu clinique auprès d'adultes",
                    "AU  - Bouchard, Claire",
                    "PY  - 2023",
                    "JO  - Santé Mentale Québec",
                    "ER  - ",
                ]
            ),
            encoding="utf-8",
        )

        bib_file = self.tmp_path / "zotero.bib"
        bib_file.write_text(
            "\n".join(
                [
                    "@article{tremblay2024dup,",
                    "  title = {Thérapie cognitivo-comportementale pour l'anxiété généralisée : essai randomisé},",
                    "  author = {Tremblay, Marc and Gagnon, Sophie},",
                    "  year = {2024},",
                    "  doi = {10.1000/TCC.2024.001},",
                    "  journal = {Revue Canadienne de Psychologie}",
                    "}",
                    "@article{lavoie2022,",
                    "  title = {Activité physique adaptée et dépression post-partum},",
                    "  author = {Lavoie, Éric},",
                    "  year = {2022},",
                    "  doi = {10.1000/apa.2022.003}",
                    "}",
                ]
            ),
            encoding="utf-8",
        )

        # Export ASReview :
        # - pub_1 (doublon DOI avec RIS/BibTeX) -> inclus criblage + inclus éligibilité
        # - pub_2 (doublon titre sans accents/ponctuation) -> inclus criblage, exclu texte intégral
        # - lavoie2022 (doublon DOI) -> exclu au criblage
        # - study_4 (nouvelle notice) -> inclus criblage mais texte intégral non récupéré
        # - study_5 (nouvelle notice) -> non encore criblée (asreview_labeled=0)
        csv_file = self.tmp_path / "asreview_export.csv"
        with csv_file.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(
                handle,
                fieldnames=[
                    "record_id",
                    "title",
                    "authors",
                    "year",
                    "doi",
                    "included",
                    "asreview_labeled",
                    "full_text_retrieved",
                    "eligibility_decision",
                    "exclusion_reason",
                ],
            )
            writer.writeheader()
            writer.writerow(
                {
                    "record_id": "asr_1",
                    "title": "Thérapie cognitivo-comportementale pour l'anxiété généralisée : essai randomisé",
                    "authors": "Tremblay, Marc; Gagnon, Sophie",
                    "year": "2024",
                    "doi": "doi:10.1000/tcc.2024.001",
                    "included": "1",
                    "asreview_labeled": "1",
                    "full_text_retrieved": "1",
                    "eligibility_decision": "included",
                    "exclusion_reason": "",
                }
            )
            writer.writerow(
                {
                    "record_id": "asr_2",
                    "title": "Pleine conscience en milieu clinique aupres d adultes!",
                    "authors": "Bouchard, Claire",
                    "year": "2023",
                    "doi": "",
                    "included": "1",
                    "asreview_labeled": "1",
                    "full_text_retrieved": "1",
                    "eligibility_decision": "excluded",
                    "exclusion_reason": "Absence de groupe contrôle",
                }
            )
            writer.writerow(
                {
                    "record_id": "asr_3",
                    "title": "Activité physique adaptée et dépression post-partum",
                    "authors": "Lavoie, Éric",
                    "year": "2022",
                    "doi": "10.1000/apa.2022.003",
                    "included": "0",
                    "asreview_labeled": "1",
                    "full_text_retrieved": "1",
                    "eligibility_decision": "",
                    "exclusion_reason": "",
                }
            )
            writer.writerow(
                {
                    "record_id": "asr_4",
                    "title": "Intervention numérique brève contre l'insomnie chronique",
                    "authors": "Roy, Julie",
                    "year": "2025",
                    "doi": "10.1000/ins.2025.004",
                    "included": "1",
                    "asreview_labeled": "1",
                    "full_text_retrieved": "0",
                    "eligibility_decision": "",
                    "exclusion_reason": "",
                }
            )
            writer.writerow(
                {
                    "record_id": "asr_5",
                    "title": "Protocole préliminaire de thérapie d'acceptation",
                    "authors": "Côté, Alain",
                    "year": "2025",
                    "doi": "10.1000/act.2025.005",
                    "included": "",
                    "asreview_labeled": "0",
                    "full_text_retrieved": "1",
                    "eligibility_decision": "",
                    "exclusion_reason": "",
                }
            )

        return ris_file, bib_file, csv_file

    def _create_sample_article_text(self, name: str, author_year: str, es: str, se: str, n_tot: int) -> Path:
        """Crée un article multi-pages réaliste avec marqueurs de page et tableau Markdown."""
        article = self.tmp_path / name
        n_int = n_tot // 2
        n_ctrl = n_tot - n_int
        article.write_text(
            "\n".join(
                [
                    "--- PAGE 1 ---",
                    f"{author_year} — Efficacité d'une intervention cognitivo-comportementale au Canada.",
                    "Cette étude présente un essai contrôlé randomisé conduit dans deux cliniques au Canada.",
                    "",
                    "--- PAGE 2 ---",
                    f"Méthode : Au total, N = {n_tot} participants ont été randomisés.",
                    f"Le groupe intervention comprenait n = {n_int} adultes et le groupe contrôle comptait n = {n_ctrl} adultes.",
                    "Les symptômes ont été mesurés à l'aide des échelles GAD-7 et PHQ-9.",
                    "",
                    "| Groupe | Effectif | Moyenne post-test |",
                    "| --- | --- | --- |",
                    f"| Intervention | {n_int} | 6.2 |",
                    f"| Contrôle | {n_ctrl} | 10.4 |",
                    "",
                    "--- PAGE 3 ---",
                    f"Résultats : Une réduction significative des symptômes anxieux a été observée (p < 0.01).",
                    f"La taille d'effet standardisée était de Hedges' g = {es} (SE = {se}).",
                ]
            ),
            encoding="utf-8",
        )
        return article

    def test_1_ingestion_deduplication_and_prisma_counts(self) -> None:
        """Vérifie le dédoublonnage RIS/BibTeX/ASReview CSV et les comptes exacts PRISMA 2020."""
        ris_file, bib_file, csv_file = self._create_sample_corpus_files()
        out_json = self.tmp_path / "corpus.json"

        result = ingest_corpus([ris_file, bib_file, csv_file], audit_logger=self.audit, output_json=out_json)
        c = result.prisma_counts

        # Total brut : 2 (RIS) + 2 (BIB) + 5 (CSV) = 9
        self.assertEqual(c.records_identified, 9)
        # Doublons : tremblay (x2 doublons), bouchard (x1 doublon titre), lavoie (x1 doublon DOI) = 4
        self.assertEqual(c.records_removed_duplicates, 4)
        self.assertEqual(c.records_after_deduplication, 5)
        # 1 notice non criblée (asr_5) -> 4 criblées
        self.assertEqual(c.records_unscreened, 1)
        self.assertEqual(c.records_screened, 4)
        # 1 exclue au criblage (lavoie) -> 3 recherchées en texte intégral
        self.assertEqual(c.records_excluded_screening, 1)
        self.assertEqual(c.reports_sought_retrieval, 3)
        # 1 texte intégral non récupéré (asr_4) -> 2 évaluées pour éligibilité
        self.assertEqual(c.reports_not_retrieved, 1)
        self.assertEqual(c.reports_assessed_eligibility, 2)
        # 1 exclue à l'éligibilité (bouchard) -> 1 étude incluse (tremblay)
        self.assertEqual(c.reports_excluded_eligibility, 1)
        self.assertEqual(c.eligibility_exclusion_reasons, {"Absence de groupe contrôle": 1})
        self.assertEqual(c.studies_included, 1)

        # Vérification du journal d'audit JSONL
        entries = self.audit.read_entries()
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["step"], "ingestion")
        self.assertEqual(entries[0]["input_hashes"][str(ris_file)], sha256_file(ris_file))

    def test_2_page_anchored_parsing_and_mock_extraction(self) -> None:
        """Vérifie le parsing page par page, l'extraction --mock ancrée et le statut `a_verifier`."""
        article = self._create_sample_article_text("etude_tremblay.txt", "Tremblay et al. (2024)", "-0.65", "0.18", 120)
        doc = parse_document(article, backend="plaintext", audit_logger=self.audit)

        self.assertEqual(doc.num_pages, 3)
        self.assertEqual(len(doc.get_page(2).tables), 1)  # type: ignore[union-attr]
        self.assertEqual(doc.get_page(2).tables[0].headers, ["Groupe", "Effectif", "Moyenne post-test"])  # type: ignore[union-attr]

        schema = ExtractionSchema.from_json_file(SCHEMA_PATH)
        extraction = extract_study(
            doc,
            schema,
            study_id="tremblay2024",
            mock=True,
            strict_anchors=True,
            audit_logger=self.audit,
        )

        # Statut `a_verifier` obligatoire par défaut
        self.assertEqual(extraction.status, "a_verifier")
        self.assertIsNone(extraction.validated_by)

        # Valeurs et numéros de page exacts
        self.assertEqual(extraction.fields["country"].value, "Canada")
        self.assertEqual(extraction.fields["country"].page, 1)
        self.assertEqual(extraction.fields["study_design"].value, "ECR")
        self.assertEqual(extraction.fields["study_design"].page, 1)
        self.assertEqual(extraction.fields["n_total"].value, 120)
        self.assertEqual(extraction.fields["n_total"].page, 2)
        self.assertEqual(extraction.fields["n_intervention"].value, 60)
        self.assertEqual(extraction.fields["n_control"].value, 60)
        self.assertEqual(extraction.fields["instruments"].value, ["GAD-7", "PHQ-9"])
        self.assertEqual(extraction.fields["instruments"].page, 2)
        self.assertAlmostEqual(extraction.fields["effect_size"].value, -0.65, places=6)
        self.assertEqual(extraction.fields["effect_size"].page, 3)
        self.assertAlmostEqual(extraction.fields["effect_size_se"].value, 0.18, places=6)

        # Chaque champ extrait possède une citation exacte vérifiée sur la bonne page
        for field_obj in extraction.fields.values():
            self.assertTrue(field_obj.quote.strip())
            self.assertGreaterEqual(field_obj.page, 1)
            self.assertTrue(field_obj.verified_anchor)
            self.assertTrue(verify_citation_anchor(doc, field_obj.quote, field_obj.page))

    def test_3_citation_and_page_mandatory(self) -> None:
        """Vérifie qu'un champ sans citation exacte ou sans numéro de page valide est refusé."""
        with self.assertRaises(CitationAnchorError):
            ExtractedField(field_name="n_total", value=120, quote="", page=2)

        with self.assertRaises(CitationAnchorError):
            ExtractedField(field_name="n_total", value=120, quote="N = 120 participants", page=0)

    def test_4_cohen_kappa_exact_known_cases_and_disagreement_report(self) -> None:
        """Vérifie le calcul analytique exact du Kappa de Cohen sur des cas de référence."""
        # Cas 1 : Accord parfait -> kappa = 1.0
        res_perfect = compute_cohen_kappa(["in", "in", "ex", "ex"], ["in", "in", "ex", "ex"])
        self.assertAlmostEqual(res_perfect.observed_agreement, 1.0, places=10)
        self.assertAlmostEqual(res_perfect.kappa, 1.0, places=10)

        # Cas 2 : Indépendance exacte (accord égal au hasard) -> kappa = 0.0
        # Matrice 2x2 symétrique uniforme : [[25, 25], [25, 25]] -> p_o = 0.5, p_e = 0.5 -> kappa = 0.0
        a_chance = ["1"] * 50 + ["0"] * 50
        b_chance = ["1"] * 25 + ["0"] * 25 + ["1"] * 25 + ["0"] * 25
        res_chance = compute_cohen_kappa(a_chance, b_chance)
        self.assertAlmostEqual(res_chance.observed_agreement, 0.5, places=10)
        self.assertAlmostEqual(res_chance.expected_agreement, 0.5, places=10)
        self.assertAlmostEqual(res_chance.kappa, 0.0, places=10)

        # Cas 3 : Cas classique analytique (matrice 2x2 connue : a=20, b=5, c=10, d=15; N=50)
        # p_o = (20 + 15) / 50 = 0.70
        # p_yes = (25/50)*(30/50) = 0.30 ; p_no = (25/50)*(20/50) = 0.20 -> p_e = 0.50
        # kappa = (0.70 - 0.50) / (1 - 0.50) = 0.40 exactement
        a_ref = ["oui"] * 20 + ["oui"] * 5 + ["non"] * 10 + ["non"] * 15
        b_ref = ["oui"] * 20 + ["non"] * 5 + ["oui"] * 10 + ["non"] * 15
        res_ref = compute_cohen_kappa(a_ref, b_ref)
        self.assertAlmostEqual(res_ref.observed_agreement, 0.70, places=10)
        self.assertAlmostEqual(res_ref.expected_agreement, 0.50, places=10)
        self.assertAlmostEqual(res_ref.kappa, 0.40, places=10)
        self.assertEqual(res_ref.n_disagreements, 15)
        self.assertIsNotNone(res_ref.standard_error)

        # Cas 4 : Multi-classes (3 catégories) + rapport des désaccords à arbitrer
        rater_a = {
            "S1": {"value": "ECR", "title": "Étude 1"},
            "S2": {"value": "cohorte", "title": "Étude 2"},
            "S3": {"value": "transversal", "title": "Étude 3"},
            "S4": {"value": "ECR", "title": "Étude 4"},
        }
        rater_b = {
            "S1": {"value": "ECR", "title": "Étude 1"},
            "S2": {"value": "quasi-experimental", "title": "Étude 2"},
            "S3": {"value": "transversal", "title": "Étude 3"},
            "S4": {"value": "ECR", "title": "Étude 4"},
        }
        report_json = self.tmp_path / "irr.json"
        report_md = self.tmp_path / "irr.md"
        report = evaluate_inter_rater(
            rater_a,
            rater_b,
            rater_a_name="Humain A",
            rater_b_name="Humain B",
            compared_field="study_design",
            audit_logger=self.audit,
            output_json=report_json,
            output_md=report_md,
        )
        # p_o = 3/4 = 0.75 ; p_e = (2/4)*(2/4) + (1/4)*(0) + (1/4)*(1/4) + 0 = 0.25 + 0.0625 = 0.3125
        # kappa = (0.75 - 0.3125) / (1 - 0.3125) = 0.4375 / 0.6875 = 7/11
        self.assertAlmostEqual(report.metrics.kappa, 7 / 11, places=10)
        self.assertEqual(len(report.disagreements), 1)
        self.assertEqual(report.disagreements[0].record_id, "S2")
        self.assertEqual(report.disagreements[0].arbitration_status, "a_arbitrer")
        self.assertTrue(report_json.exists())
        self.assertIn("S2", report_md.read_text(encoding="utf-8"))

    def test_5_export_blocks_unvalidated_and_generates_metafor_bundle(self) -> None:
        """Vérifie le blocage des études `a_verifier`, puis l'export complet après validation."""
        schema = ExtractionSchema.from_json_file(SCHEMA_PATH)
        art1 = self._create_sample_article_text("s1.txt", "Tremblay et al. (2024)", "-0.65", "0.18", 120)
        art2 = self._create_sample_article_text("s2.txt", "Bouchard et al. (2023)", "-0.42", "0.21", 86)

        ext1 = extract_study(parse_document(art1), schema, study_id="tremblay2024", mock=True)
        ext2 = extract_study(parse_document(art2), schema, study_id="bouchard2023", mock=True)

        # Tentative d'export AVANT validation -> doit être bloquée en mode strict
        bundle_dir = self.tmp_path / "export_bundle"
        with self.assertRaises(UnvalidatedStudyError) as ctx:
            export_metafor_bundle([ext1, ext2], bundle_dir, strict=True, audit_logger=self.audit)
        self.assertIn("tremblay2024", str(ctx.exception))
        self.assertFalse((bundle_dir / "etudes_validees.csv").exists())

        # Validation humaine d'une seule étude -> encore bloqué en mode strict
        validate_extraction(ext1, reviewer="Dre Gagnon", notes="OK", audit_logger=self.audit)
        with self.assertRaises(UnvalidatedStudyError) as ctx2:
            export_metafor_bundle([ext1, ext2], bundle_dir, strict=True, audit_logger=self.audit)
        self.assertIn("bouchard2023", str(ctx2.exception))

        # Validation de la seconde étude + ingestion pour comptes PRISMA
        validate_extraction(ext2, reviewer="Dr Pelletier", notes="OK", audit_logger=self.audit)
        ris_file, bib_file, csv_file = self._create_sample_corpus_files()
        ingested = ingest_corpus([ris_file, bib_file, csv_file])

        bundle = export_metafor_bundle(
            [ext1, ext2],
            bundle_dir,
            prisma_counts=ingested.prisma_counts,
            strict=True,
            audit_logger=self.audit,
        )

        self.assertEqual(bundle.exported_count, 2)
        self.assertTrue(bundle.csv_path.exists())
        self.assertTrue(bundle.r_script_path.exists())
        self.assertIsNotNone(bundle.prisma_json_path)
        self.assertIsNotNone(bundle.prisma_md_path)

        # Vérifier le contenu du CSV propre
        with bundle.csv_path.open("r", encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle))
        self.assertEqual(len(rows), 2)
        self.assertEqual({r["study_id"] for r in rows}, {"tremblay2024", "bouchard2023"})
        self.assertTrue(all(r["status"] == "valide" for r in rows))
        self.assertEqual(rows[0]["effect_size"], "-0.65")

        # Vérifier le script R metafor
        r_content = bundle.r_script_path.read_text(encoding="utf-8")
        self.assertIn("library(metafor)", r_content)
        self.assertIn("rma(", r_content)
        self.assertIn("forest(", r_content)
        self.assertIn("funnel(", r_content)
        self.assertIn("regtest(", r_content)
        self.assertIn("leave1out(", r_content)

        # Vérifier le résumé PRISMA JSON et Markdown
        prisma_json = json.loads(bundle.prisma_json_path.read_text(encoding="utf-8"))  # type: ignore[union-attr]
        self.assertEqual(prisma_json["records_identified"], 9)
        self.assertEqual(prisma_json["studies_validated_for_synthesis"], 2)
        prisma_md = bundle.prisma_md_path.read_text(encoding="utf-8")  # type: ignore[union-attr]
        self.assertIn("PRISMA 2020", prisma_md)
        self.assertIn("```mermaid", prisma_md)

    def test_6_cli_end_to_end_pipeline(self) -> None:
        """Vérifie le fonctionnement complet de la CLI `kit-prisma` de bout en bout."""
        article = self._create_sample_article_text("cli_art.txt", "Roy et al. (2025)", "-0.55", "0.19", 90)
        ext_json = self.tmp_path / "cli_ext.json"
        out_dir = self.tmp_path / "cli_export"

        rc_ext = cli_main(
            [
                "--audit-log",
                str(self.audit_path),
                "extract",
                str(article),
                "--study-id",
                "roy2025",
                "--mock",
                "-o",
                str(ext_json),
            ]
        )
        self.assertEqual(rc_ext, 0)
        self.assertEqual(json.loads(ext_json.read_text(encoding="utf-8"))["status"], "a_verifier")

        rc_val = cli_main(
            [
                "--audit-log",
                str(self.audit_path),
                "validate",
                str(ext_json),
                "--reviewer",
                "Dr Morin",
            ]
        )
        self.assertEqual(rc_val, 0)
        self.assertEqual(json.loads(ext_json.read_text(encoding="utf-8"))["status"], "valide")

        rc_exp = cli_main(
            [
                "--audit-log",
                str(self.audit_path),
                "export",
                str(ext_json),
                "-o",
                str(out_dir),
            ]
        )
        self.assertEqual(rc_exp, 0)
        self.assertTrue((out_dir / "etudes_validees.csv").exists())
        self.assertTrue((out_dir / "analyse_metafor.R").exists())

        # Le journal d'audit contient bien les 4 étapes (parsing, extraction, validation, export)
        audit_entries = self.audit.read_entries()
        steps = [e["step"] for e in audit_entries]
        self.assertEqual(steps, ["parsing", "extraction", "validation", "export_metafor"])


if __name__ == "__main__":
    unittest.main()
