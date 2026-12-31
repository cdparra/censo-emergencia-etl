import csv
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from reporte_nna import FAMILY_HEADERS, NNA_HEADERS, OUTPUT_NAME, create_nna_report


class NnaReportTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.directory = Path(self.temporary.name)
        self.config = {"dir_zona2_anon": str(self.directory)}
        self._write_csv(
            "hogares.csv",
            ["hh_key", "albergue", "albergue_otro"],
            [["HOUSEHOLD_PRIVATE_KEY", "Centro", ""]],
        )
        self._write_csv(
            "familias.csv",
            [
                "fam_key",
                "hh_key",
                "nna_separados",
                "riesgo",
                "seguro",
                "necesidades",
                "sint_fam",
                "hay_discap",
                "hay_enf",
                "perdio_ingreso",
                "apoyo_estado",
            ],
            [[
                "FAMILY_PRIVATE_KEY",
                "HOUSEHOLD_PRIVATE_KEY",
                "1",
                "si",
                "no",
                "alimentos agua ropa_ninos ropa_ninas panales formula medicamentos "
                "atencion_medica colchones apoyo_psicosocial",
                "diarrea fiebre",
                "si",
                "si",
                "si",
                "Tekopora Abrazo",
            ]],
        )
        self._write_csv(
            "personas.csv",
            [
                "fam_key",
                "sexo",
                "tiene_ci",
                "tramo_bebe",
                "indigena",
                "embarazada",
                "escolar",
                "actividades_nna",
                "edad",
                "frn",
                "fjefemenor",
                "relacion_jefe",
            ],
            [
                [
                    "FAMILY_PRIVATE_KEY",
                    "femenino",
                    "no",
                    "",
                    "no",
                    "no",
                    "no",
                    "trabajo cuida familiares",
                    "4",
                    "0",
                    "0",
                    "hija",
                ],
                [
                    "FAMILY_PRIVATE_KEY",
                    "femenino",
                    "si",
                    "si",
                    "si",
                    "si",
                    "si",
                    "",
                    "16",
                    "1",
                    "1",
                    "jefa",
                ],
            ],
        )

    def tearDown(self):
        self.temporary.cleanup()

    def _write_csv(self, name, headers, rows):
        with (self.directory / name).open("w", encoding="utf-8-sig", newline="") as target:
            writer = csv.writer(target)
            writer.writerow(headers)
            writer.writerows(rows)

    def test_generates_aggregate_sheets_without_exporting_identifiers(self):
        try:
            import openpyxl
        except ImportError:
            self.skipTest("openpyxl is not installed")

        output = create_nna_report(self.config, unlinked=False)

        self.assertEqual(output.name, OUTPUT_NAME)
        workbook = openpyxl.load_workbook(output, read_only=True, data_only=True)
        self.assertEqual(
            workbook.sheetnames,
            ["Resumen", "Familias con NNA", "NNA por albergue", "Qué hacer"],
        )
        families = workbook["Familias con NNA"]
        self.assertEqual(
            [
                families.cell(4, column).value
                for column in range(1, len(FAMILY_HEADERS) + 1)
            ],
            FAMILY_HEADERS,
        )
        self.assertEqual(families["A5"].value, "Centro")
        self.assertEqual(families["F5"].value, 1)
        self.assertEqual(families["G5"].value, 1)
        self.assertEqual(families["I5"].value, 1)
        self.assertEqual(families["J5"].value, 1)
        self.assertEqual(families["K5"].value, 1)

        children = workbook["NNA por albergue"]
        self.assertEqual(
            [
                children.cell(4, column).value
                for column in range(1, len(NNA_HEADERS) + 1)
            ],
            NNA_HEADERS,
        )
        self.assertEqual(children["A5"].value, "Centro")
        self.assertEqual(children["F5"].value, 2)
        self.assertEqual(children["G5"].value, 2)
        self.assertEqual(children["J5"].value, 0)
        self.assertEqual(children["K5"].value, 1)
        self.assertEqual(children["N5"].value, 1)
        self.assertEqual(children["R5"].value, 1)
        self.assertEqual(children["S5"].value, 1)
        self.assertEqual(children["U5"].value, 1)
        self.assertEqual(children["V5"].value, 1)
        self.assertEqual(children["W5"].value, 1)
        exported_values = [
            cell.value
            for sheet in workbook.worksheets
            for row in sheet.iter_rows()
            for cell in row
        ]
        self.assertNotIn("HOUSEHOLD_PRIVATE_KEY", exported_values)
        self.assertNotIn("FAMILY_PRIVATE_KEY", exported_values)
        workbook.close()

    def test_does_not_classify_family_as_only_minors_with_adult_or_unknown_age(self):
        try:
            import openpyxl
        except ImportError:
            self.skipTest("openpyxl is not installed")

        people_path = self.directory / "personas.csv"
        with people_path.open("a", encoding="utf-8", newline="") as target:
            csv.writer(target).writerow(
                [
                    "FAMILY_PRIVATE_KEY",
                    "masculino",
                    "si",
                    "",
                    "no",
                    "no",
                    "",
                    "",
                    "18",
                    "0",
                    "0",
                    "hijo",
                ]
            )
        output = create_nna_report(self.config, unlinked=False)
        workbook = openpyxl.load_workbook(output, read_only=True, data_only=True)
        adult_only_minors = workbook["Familias con NNA"]["J5"].value
        workbook.close()
        self.assertEqual(adult_only_minors, 0)

        with people_path.open("r", encoding="utf-8-sig", newline="") as source:
            rows = list(csv.reader(source))
        rows[-1][8] = ""
        with people_path.open("w", encoding="utf-8-sig", newline="") as target:
            csv.writer(target).writerows(rows)
        output = create_nna_report(self.config, unlinked=False)
        workbook = openpyxl.load_workbook(output, read_only=True, data_only=True)
        unknown_only_minors = workbook["Familias con NNA"]["J5"].value
        workbook.close()
        self.assertEqual(unknown_only_minors, 0)

    def test_unlinked_source_report_is_saved_in_configured_public_directory(self):
        unlinked_directory = self.directory / "desvinculados"
        unlinked_directory.mkdir()
        for name in ("hogares.csv", "familias.csv", "personas.csv"):
            shutil.copyfile(self.directory / name, unlinked_directory / name)

        output = create_nna_report(self.config, unlinked=True)

        self.assertEqual(output.parent, self.directory)

    def test_alternative_shelter_is_aggregated_under_official_name_with_map_data(self):
        try:
            import openpyxl
        except ImportError:
            self.skipTest("openpyxl is not installed")

        with (self.directory / "hogares.csv").open(
            "w", encoding="utf-8-sig", newline=""
        ) as target:
            writer = csv.writer(target)
            writer.writerow(["hh_key", "albergue", "albergue_otro"])
            writer.writerow(["HOUSEHOLD_PRIVATE_KEY", "CENTRO alternativo", ""])
        (self.directory / "refugios_unificado.json").write_text(
            json.dumps(
                [
                    {
                        "name_kobo": "centro_oficial",
                        "label_kobo": "Centro Oficial",
                        "lat": -25.3,
                        "lon": -57.6,
                        "link_asu": "https://maps.example/centro",
                    }
                ],
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        (self.directory / "refugios_otros.json").write_text(
            json.dumps({"Centro alternativo": "centro_oficial"}),
            encoding="utf-8",
        )

        with patch("reporte_nna.SHELTER_DATA_DIRECTORY", self.directory):
            output = create_nna_report(self.config, unlinked=False)

        workbook = openpyxl.load_workbook(output, read_only=False, data_only=True)
        for sheet_name in ("NNA por albergue", "Familias con NNA"):
            sheet = workbook[sheet_name]
            self.assertEqual(sheet["A5"].value, "centro_oficial")
            self.assertEqual(sheet["B5"].value, "Centro Oficial")
            self.assertEqual(sheet["C5"].value, -25.3)
            self.assertEqual(sheet["D5"].value, -57.6)
            self.assertEqual(sheet["E5"].value, "Abrir mapa")
            self.assertEqual(
                sheet["E5"].hyperlink.target,
                "https://maps.example/centro",
            )
        workbook.close()


if __name__ == "__main__":
    unittest.main()
