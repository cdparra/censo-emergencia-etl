import csv
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import etl_censo
from proteccion_datos import obtener_fernet


class FakeResponse:
    def __init__(self, data):
        self.data = data

    def raise_for_status(self):
        return None

    def json(self):
        return self.data


def crear_configuracion_prueba(directorio: Path):
    settings = {
        "kobo_server": "https://kobo.example",
        "api_token": "test-token",
        "asset_uuid": ["form-uno", "form-dos"],
        "secret_salt": "test-salt",
        "encryption_key": "test-encryption-key",
        "modo_edad_personas": "exacta",
        "dir_zona1_pii": str(directorio / "pii"),
        "dir_zona2_anon": str(directorio / "public"),
        "households_filename": "hogares_01",
        "families_filename": "familias_01",
        "people_filename": "personas_01",
    }
    tables = {
        "hh_pii": {
            "hh_key": "$hh_key",
            "kobo_uuid": {"field": "_uuid"},
            "private_name": "enc_nombre",
        },
        "hh_anon": {
            "hh_key": "$hh_key_public",
            "site_name": "site",
            "family_total": {
                "field": "family_total",
                "fallback_context": "family_count",
            },
        },
        "fam_pii": {
            "fam_key": "$fam_key",
            "hh_key": "$hh_key",
            "private_family": "private_family",
        },
        "fam_anon": {
            "fam_key": "$fam_key_public",
            "hh_key": "$hh_key_public",
            "neighborhood": "neighborhood",
            "family_number": {
                "field": "family_number",
                "fallback_context": "family_index",
            },
        },
        "per_pii": {
            "person_key": "$person_key",
            "fam_key": "$fam_key",
            "hh_key": "$hh_key",
            "private_person": "private_person",
        },
        "per_anon": {
            "person_key": "$person_key_public",
            "fam_key": "$fam_key_public",
            "hh_key": "$hh_key_public",
            "person_number": {
                "field": "person_number",
                "fallback_context": "person_index",
            },
            "occupation": "occupation",
        },
    }
    data_config = {
        "schema": {
            "families_field": "familias",
            "people_field": "integrantes",
            "age_field": "edad",
            "tables": tables,
        },
        "asset_overrides": [
            {},
            {
                "families_field": "grupos",
                "people_field": "miembros",
                "tables": {
                    "hh_anon": {"site_name": "site_v2"},
                    "fam_anon": {"neighborhood": "neighborhood_v2"},
                },
            },
        ],
    }
    settings_path = directorio / "settings.json"
    data_config_path = directorio / "datos.json"
    settings_path.write_text(json.dumps(settings), encoding="utf-8")
    data_config_path.write_text(json.dumps(data_config), encoding="utf-8")
    return settings_path, data_config_path, settings


def submission(asset_uid: str, families_field: str, people_field: str, version: int):
    family = {
        "private_family": f"familia privada {asset_uid}",
        "neighborhood" if version == 1 else "neighborhood_v2": f"barrio {asset_uid}",
        people_field: [
            {
                "private_person": f"persona privada {asset_uid}",
                "occupation": "comercio",
                "edad": 30,
            }
        ],
    }
    return {
        "_uuid": "household-shared-id",
        "enc_nombre": f"encuestador {asset_uid}",
        "site" if version == 1 else "site_v2": f"albergue {asset_uid}",
        families_field: [family],
    }


class EtlConfigurationTests(unittest.TestCase):
    def test_asset_uuid_accepts_lists_and_legacy_scalar(self):
        self.assertEqual(etl_censo.normalizar_asset_uuids("form-a"), ["form-a"])
        self.assertEqual(
            etl_censo.normalizar_asset_uuids(["form-a", "form-b"]),
            ["form-a", "form-b"],
        )

    def test_asset_uuid_rejects_empty_and_duplicate_values(self):
        for value in ([], ["form-a", "form-a"], ["form-a", " "]):
            with self.subTest(value=value), self.assertRaises(ValueError):
                etl_censo.normalizar_asset_uuids(value)

    def test_default_data_config_has_schema_for_both_configured_forms(self):
        schemas = etl_censo.cargar_esquemas(Path("datos_a_descargar.json"), 2)

        self.assertEqual(len(schemas), 2)
        self.assertIn("org_base_cual", schemas[0]["tables"]["fam_pii"])
        self.assertIn("trab_principal", schemas[1]["tables"]["per_anon"])

    def test_default_schema_reads_pii_fields_from_the_household_and_keeps_age_order(self):
        schema = etl_censo.cargar_esquemas(Path("datos_a_descargar.json"), 2)[0]
        envio = {
            "_uuid": "household-1",
            "enc_nombre": "encuestador",
            "enc_celular": "099",
            "familias": [
                {
                    "integrantes": [
                        {
                            "nombres": "persona",
                            "edad": 30,
                        }
                    ]
                }
            ],
        }

        salida = etl_censo.transformar_envios(
            [envio],
            schema,
            "salt",
            "exacta",
            etl_censo.LlavesPublicas(),
        )

        self.assertEqual(salida["per_pii"][0]["enc_nombre"], "encuestador")
        self.assertEqual(salida["per_pii"][0]["enc_celular"], "099")
        columnas = list(salida["per_anon"][0])
        self.assertEqual(columnas.index("edad"), columnas.index("rango_form") + 1)

    def test_default_empty_overrides_allow_any_number_of_assets(self):
        self.assertEqual(len(etl_censo.cargar_esquemas(Path("datos_a_descargar.json"), 1)), 1)
        self.assertEqual(len(etl_censo.cargar_esquemas(Path("datos_a_descargar.json"), 3)), 3)

    def test_rejects_nonempty_override_for_an_unconfigured_asset(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "datos.json"
            path.write_text(
                json.dumps(
                    {
                        "schema": {},
                        "asset_overrides": [{}, {"families_field": "familias_v2"}],
                    }
                ),
                encoding="utf-8",
            )

            with self.assertRaisesRegex(ValueError, "asset_overrides"):
                etl_censo.cargar_esquemas(path, 1)

    def test_main_downloads_each_asset_and_consolidates_public_outputs(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            settings_path, data_path, settings = crear_configuracion_prueba(directory)
            pii_dir = directory / "pii"
            pii_dir.mkdir()
            for base in ("hogares", "familias", "personas"):
                for position in ("01", "02"):
                    (pii_dir / f"{base}_{position}_pii.csv.enc").write_bytes(b"legacy")
            (pii_dir / "otro_pii.csv.enc").write_bytes(b"preserved")

            def fake_get(url, headers, timeout):
                self.assertTrue(headers["Authorization"].startswith("Token "))
                self.assertEqual(timeout, 60)
                if "/form-uno/" in url:
                    record = submission("form-uno", "familias", "integrantes", 1)
                elif "/form-dos/" in url:
                    record = submission("form-dos", "grupos", "miembros", 2)
                else:
                    self.fail(f"UUID inesperado en la solicitud: {url}")
                return FakeResponse({"results": [record], "next": None})

            with patch("etl_censo.requests.get", side_effect=fake_get) as request:
                status = etl_censo.main(
                    [
                        "--settings",
                        str(settings_path),
                        "--data-config",
                        str(data_path),
                    ]
                )

            self.assertEqual(status, 0)
            self.assertEqual(request.call_count, 2)
            self.assertEqual(
                sorted(path.name for path in pii_dir.glob("*.csv.enc")),
                [
                    "familias_pii.csv.enc",
                    "hogares_pii.csv.enc",
                    "otro_pii.csv.enc",
                    "personas_pii.csv.enc",
                ],
            )
            for base in ("hogares", "familias", "personas"):
                self.assertTrue((directory / "public" / f"{base}.csv").is_file())

            fernet = obtener_fernet(settings["encryption_key"], settings["secret_salt"])
            encrypted_households = (pii_dir / "hogares_pii.csv.enc").read_bytes()
            private_households = list(
                csv.DictReader(
                    io.StringIO(fernet.decrypt(encrypted_households).decode("utf-8-sig"))
                )
            )
            encrypted_families = (pii_dir / "familias_pii.csv.enc").read_bytes()
            private_families = list(
                csv.DictReader(
                    io.StringIO(fernet.decrypt(encrypted_families).decode("utf-8-sig"))
                )
            )
            encrypted_people = (pii_dir / "personas_pii.csv.enc").read_bytes()
            private_people = list(
                csv.DictReader(
                    io.StringIO(fernet.decrypt(encrypted_people).decode("utf-8-sig"))
                )
            )
            self.assertEqual(len(private_households), 2)
            self.assertEqual(
                {row["private_name"] for row in private_households},
                {"encuestador form-uno", "encuestador form-dos"},
            )
            self.assertEqual(len(private_families), 2)
            self.assertEqual(len(private_people), 2)

            self.assertEqual(
                sorted(path.name for path in (directory / "public").glob("*.csv")),
                ["familias.csv", "hogares.csv", "personas.csv"],
            )
            with (directory / "public" / "hogares.csv").open(
                encoding="utf-8-sig",
                newline="",
            ) as file:
                households = list(csv.DictReader(file))
            with (directory / "public" / "familias.csv").open(
                encoding="utf-8-sig",
                newline="",
            ) as file:
                families = list(csv.DictReader(file))
            with (directory / "public" / "personas.csv").open(
                encoding="utf-8-sig",
                newline="",
            ) as file:
                people = list(csv.DictReader(file))
            self.assertEqual({row["site_name"] for row in households}, {
                "albergue form-uno",
                "albergue form-dos",
            })
            self.assertEqual(len(families), 2)
            self.assertEqual(len(people), 2)
            household_keys = {row["hh_key"] for row in households}
            family_keys = {row["fam_key"] for row in families}
            self.assertTrue(all(row["hh_key"] in household_keys for row in families))
            self.assertTrue(all(row["fam_key"] in family_keys for row in people))

    def test_empty_asset_still_writes_configured_headers(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            settings_path, data_path, settings = crear_configuracion_prueba(directory)
            response = FakeResponse({"results": [], "next": None})

            with patch("etl_censo.requests.get", return_value=response):
                status = etl_censo.main(
                    [
                        "--settings",
                        str(settings_path),
                        "--data-config",
                        str(data_path),
                    ]
                )

            self.assertEqual(status, 0)
            with (directory / "public" / "hogares.csv").open(
                encoding="utf-8-sig",
                newline="",
            ) as file:
                self.assertEqual(next(csv.reader(file)), ["hh_key", "site_name", "family_total"])

            fernet = obtener_fernet(settings["encryption_key"], settings["secret_salt"])
            encrypted = (directory / "pii" / "hogares_pii.csv.enc").read_bytes()
            private_csv = fernet.decrypt(encrypted).decode("utf-8-sig")
            self.assertEqual(
                next(csv.reader(io.StringIO(private_csv))),
                ["hh_key", "kobo_uuid", "private_name"],
            )

    def test_unlinked_mode_combines_all_assets_and_preserves_local_links(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            settings_path, data_path, settings = crear_configuracion_prueba(directory)

            def fake_get(url, headers, timeout):
                self.assertTrue(headers["Authorization"].startswith("Token "))
                self.assertEqual(timeout, 60)
                if "/form-uno/" in url:
                    record = submission("form-uno", "familias", "integrantes", 1)
                else:
                    record = submission("form-dos", "grupos", "miembros", 2)
                return FakeResponse({"results": [record], "next": None})

            with patch("etl_censo.requests.get", side_effect=fake_get):
                status = etl_censo.main(
                    [
                        "--settings",
                        str(settings_path),
                        "--data-config",
                        str(data_path),
                        "--desvincular-publicos",
                    ]
                )

            self.assertEqual(status, 0)
            public_dir = directory / "public" / "desvinculados"
            with (public_dir / "hogares.csv").open(
                encoding="utf-8-sig",
                newline="",
            ) as file:
                households = list(csv.DictReader(file))
            with (public_dir / "familias.csv").open(
                encoding="utf-8-sig",
                newline="",
            ) as file:
                families = list(csv.DictReader(file))
            with (public_dir / "personas.csv").open(
                encoding="utf-8-sig",
                newline="",
            ) as file:
                people = list(csv.DictReader(file))

            self.assertEqual(len(households), 2)
            self.assertEqual(len(families), 2)
            self.assertEqual(len(people), 2)
            household_keys = {row["hh_key"] for row in households}
            family_keys = {row["fam_key"] for row in families}
            self.assertEqual(len(household_keys), 2)
            self.assertTrue(all(row["hh_key"] in household_keys for row in families))
            self.assertTrue(all(row["fam_key"] in family_keys for row in people))
            fernet = obtener_fernet(settings["encryption_key"], settings["secret_salt"])
            encrypted = (directory / "pii" / "hogares_pii.csv.enc").read_bytes()
            private_csv = fernet.decrypt(encrypted).decode("utf-8-sig")
            private_households = list(csv.DictReader(io.StringIO(private_csv)))
            self.assertEqual(len(private_households), 2)
            self.assertTrue(
                all(row["hh_key"] not in household_keys for row in private_households)
            )


if __name__ == "__main__":
    unittest.main()
