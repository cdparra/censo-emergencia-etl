import csv
import shutil
import tempfile
import unittest
from pathlib import Path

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
            ["Resumen", "NNA por albergue", "Familias con NNA", "Qué hacer"],
        )
        children = workbook["Familias con NNA"]
        self.assertEqual(
            [children.cell(4, column).value for column in range(1, len(NNA_HEADERS) + 1)],
            NNA_HEADERS,
        )
        self.assertEqual(children["A5"].value, "Centro")
        self.assertEqual(children["B5"].value, 2)
        self.assertEqual(children["C5"].value, 2)
        self.assertEqual(children["F5"].value, 0)
        self.assertEqual(children["G5"].value, 1)
        self.assertEqual(children["K5"].value, 1)
        self.assertEqual(children["N5"].value, 1)
        self.assertEqual(children["O5"].value, 1)
        self.assertEqual(children["Q5"].value, 1)
        self.assertEqual(children["R5"].value, 1)
        self.assertEqual(children["S5"].value, 1)

        families = workbook["NNA por albergue"]
        self.assertEqual(
            [families.cell(4, column).value for column in range(1, len(FAMILY_HEADERS) + 1)],
            FAMILY_HEADERS,
        )
        self.assertEqual(families["A5"].value, "Centro")
        self.assertEqual(families["B5"].value, 1)
        self.assertEqual(families["C5"].value, 1)
        self.assertEqual(families["E5"].value, 1)
        self.assertEqual(families["F5"].value, 1)
        self.assertEqual(families["G5"].value, 1)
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
        adult_only_minors = workbook["NNA por albergue"]["F5"].value
        workbook.close()
        self.assertEqual(adult_only_minors, 0)

        with people_path.open("r", encoding="utf-8-sig", newline="") as source:
            rows = list(csv.reader(source))
        rows[-1][8] = ""
        with people_path.open("w", encoding="utf-8-sig", newline="") as target:
            csv.writer(target).writerows(rows)
        output = create_nna_report(self.config, unlinked=False)
        workbook = openpyxl.load_workbook(output, read_only=True, data_only=True)
        unknown_only_minors = workbook["NNA por albergue"]["F5"].value
        workbook.close()
        self.assertEqual(unknown_only_minors, 0)

    def test_unlinked_source_report_is_saved_in_configured_public_directory(self):
        unlinked_directory = self.directory / "desvinculados"
        unlinked_directory.mkdir()
        for name in ("hogares.csv", "familias.csv", "personas.csv"):
            shutil.copyfile(self.directory / name, unlinked_directory / name)

        output = create_nna_report(self.config, unlinked=True)

        self.assertEqual(output.parent, self.directory)


if __name__ == "__main__":
    unittest.main()
