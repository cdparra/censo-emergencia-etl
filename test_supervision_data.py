import unittest
from pathlib import Path
from unittest.mock import patch

from supervision_data import cargar_registros_supervision, filtrar_registros


ROOT = Path(__file__).resolve().parent


class SupervisionDataTests(unittest.TestCase):
    def test_projects_only_supervision_fields_from_all_configured_forms(self):
        submissions = {
            "asset-one": [
                {
                    "_submission_time": "2026-12-18T10:00:00Z",
                    "_uuid": "private-household-id",
                    "enc_nombre": "Ana",
                    "enc_celular": "0981 123456",
                    "albergue": "Centro",
                    "familias": [{"nro_vivienda": "12", "telefono": "private"}],
                    "private_answer": "not returned",
                }
            ],
            "asset-two": [
                {
                    "_submission_time": "2026-12-18T11:00:00Z",
                    "enc_nombre": "Luis",
                    "enc_celular": "0982 654321",
                    "albergue": "Norte",
                    "familias": [{"nro_vivienda": "23"}],
                }
            ],
        }

        def fake_download(server, asset, token):
            self.assertEqual(server, "https://kobo.example")
            self.assertEqual(token, "test-token")
            return submissions[asset]

        with patch(
            "supervision_data.descargar_todos_los_envios",
            side_effect=fake_download,
        ):
            records = cargar_registros_supervision(
                {
                    "asset_uuid": ["asset-one", "asset-two"],
                    "kobo_server": "https://kobo.example",
                    "api_token": "test-token",
                },
                ROOT / "datos_a_descargar.json",
            )

        self.assertEqual(
            records,
            [
                {
                    "submitted_at": "2026-12-18T10:00:00Z",
                    "enumerator": "Ana",
                    "phone": "0981 123456",
                    "shelter": "Centro",
                    "housing_numbers": ["12"],
                    "form": "Formulario 01",
                },
                {
                    "submitted_at": "2026-12-18T11:00:00Z",
                    "enumerator": "Luis",
                    "phone": "0982 654321",
                    "shelter": "Norte",
                    "housing_numbers": ["23"],
                    "form": "Formulario 02",
                },
            ],
        )

    def test_filters_by_accent_insensitive_name_phone_and_shelter(self):
        records = [
            {
                "submitted_at": "2026-12-18T10:00:00Z",
                "enumerator": "Ána López",
                "phone": "0981 123456",
                "shelter": "Centro",
                "housing_numbers": ["12"],
                "form": "Formulario 01",
            },
            {
                "submitted_at": "2026-12-18T11:00:00Z",
                "enumerator": "Luis",
                "phone": "0982 654321",
                "shelter": "Norte",
                "housing_numbers": ["23"],
                "form": "Formulario 02",
            },
        ]

        self.assertEqual(
            [item["enumerator"] for item in filtrar_registros(records, "ana", "centro")],
            ["Ána López"],
        )
        self.assertEqual(
            [item["enumerator"] for item in filtrar_registros(records, "0982-65", "")],
            ["Luis"],
        )


if __name__ == "__main__":
    unittest.main()
