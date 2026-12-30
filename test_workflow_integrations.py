import importlib.util
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from workflow_integrations import (
    DEPLOYMENT_FILES,
    DEPLOYMENT_PACKAGE_NAME,
    WorkflowIntegrationError,
    _drive_service,
    build_power_query_formula,
    create_deployment_package,
    public_csv_files,
    upload_public_csvs,
    upload_workbook_to_drive,
)


class FakeDriveRequest:
    def __init__(self, result):
        self.result = result

    def execute(self):
        return self.result


class FakeDriveFiles:
    def __init__(self, existing=None):
        self.existing = existing or []
        self.updated = []
        self.created = []

    def list(self, **kwargs):
        return FakeDriveRequest({"files": self.existing})

    def update(self, **kwargs):
        self.updated.append(kwargs)
        return FakeDriveRequest({"id": kwargs["fileId"]})

    def create(self, **kwargs):
        self.created.append(kwargs)
        return FakeDriveRequest({"id": "new-file"})


class FakeDriveService:
    def __init__(self, files):
        self.file_api = files

    def files(self):
        return self.file_api


class FakeHttpError(Exception):
    pass


class FakeAuthError(Exception):
    pass


class WorkflowIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.public_dir = self.root / "public"
        self.unlinked_dir = self.public_dir / "desvinculados"
        self.public_dir.mkdir()
        self.unlinked_dir.mkdir()
        self.config = {
            "dir_zona2_anon": str(self.public_dir),
            "google_drive_folder_id": "drive-folder-123",
        }
        for directory in (self.public_dir, self.unlinked_dir):
            for table in ("hogares", "familias", "personas"):
                (directory / f"{table}.csv").write_text("id\n1\n", encoding="utf-8")

    def tearDown(self):
        self.temporary.cleanup()

    def test_selects_public_csvs_from_requested_linkage_mode(self):
        source, by_table = public_csv_files(self.config, unlinked=True)

        self.assertEqual(source, self.unlinked_dir)
        self.assertEqual(
            [path.name for paths in by_table.values() for path in paths],
            ["hogares.csv", "familias.csv", "personas.csv"],
        )

    def test_selects_consolidated_linked_csvs_over_legacy_numbered_files(self):
        for table in ("hogares", "familias", "personas"):
            (self.public_dir / f"{table}_01.csv").write_text("id\n2\n", encoding="utf-8")

        source, by_table = public_csv_files(self.config, unlinked=False)

        self.assertEqual(source, self.public_dir)
        self.assertEqual(
            [path.name for paths in by_table.values() for path in paths],
            ["hogares.csv", "familias.csv", "personas.csv"],
        )

    def test_power_query_reads_consolidated_or_numbered_csvs_from_local_folder(self):
        formula = build_power_query_formula(self.unlinked_dir, "hogares", "hogares")

        self.assertIn("Folder.Contents(", formula)
        self.assertIn('FileName = Text.Lower("hogares.csv")', formula)
        self.assertIn('Text.Select(NumberedSuffix, {"0", "1", "2"', formula)
        self.assertIn("Table.Combine(Tables)", formula)
        self.assertIn("EsquemaInconsistente", formula)
        self.assertIn(str(self.unlinked_dir), formula)

    def test_drive_upload_updates_existing_names_and_creates_missing_files(self):
        existing = [{"id": "existing-hogares", "name": "hogares.csv"}]
        files_api = FakeDriveFiles(existing)
        service = FakeDriveService(files_api)

        with patch(
            "workflow_integrations._drive_service",
            return_value=(service, lambda *args, **kwargs: args[0], FakeHttpError, FakeAuthError),
        ):
            uploaded = upload_public_csvs(self.config, unlinked=True)

        self.assertEqual(uploaded, ["hogares.csv", "familias.csv", "personas.csv"])
        self.assertEqual([item["fileId"] for item in files_api.updated], ["existing-hogares"])
        self.assertEqual(
            [item["body"]["name"] for item in files_api.created],
            ["familias.csv", "personas.csv"],
        )
        self.assertTrue(all(item["body"]["parents"] == ["drive-folder-123"] for item in files_api.created))

    def test_drive_upload_stops_on_duplicate_names_without_mutating_drive(self):
        existing = [
            {"id": "first", "name": "hogares.csv"},
            {"id": "second", "name": "hogares.csv"},
        ]
        files_api = FakeDriveFiles(existing)
        service = FakeDriveService(files_api)

        with patch(
            "workflow_integrations._drive_service",
            return_value=(service, lambda *args, **kwargs: args[0], FakeHttpError, FakeAuthError),
        ):
            with self.assertRaises(WorkflowIntegrationError):
                upload_public_csvs(self.config, unlinked=True)

        self.assertEqual(files_api.updated, [])
        self.assertEqual(files_api.created, [])

    def test_uploads_workbook_to_drive_and_updates_existing_file(self):
        workbook = self.public_dir / "censo_datos_publicos_unificados.xlsx"
        workbook.write_bytes(b"workbook")
        files_api = FakeDriveFiles([{"id": "existing-workbook", "name": workbook.name}])
        service = FakeDriveService(files_api)

        with patch(
            "workflow_integrations._drive_service",
            return_value=(
                service,
                lambda *args, **kwargs: args[0],
                FakeHttpError,
                FakeAuthError,
            ),
        ):
            uploaded = upload_workbook_to_drive(self.config)

        self.assertEqual(uploaded, [workbook.name])
        self.assertEqual([item["fileId"] for item in files_api.updated], ["existing-workbook"])
        self.assertEqual(files_api.created, [])

    def test_workbook_upload_requires_existing_workbook_before_drive_auth(self):
        with patch("workflow_integrations._drive_service") as drive_service:
            with self.assertRaises(FileNotFoundError):
                upload_workbook_to_drive(self.config)

        drive_service.assert_not_called()

    def test_rejects_invalid_drive_folder_id_before_authorization(self):
        self.config["google_drive_folder_id"] = "folder'id"

        with patch("workflow_integrations._drive_service") as drive_service:
            with self.assertRaises(ValueError):
                upload_public_csvs(self.config, unlinked=True)

        drive_service.assert_not_called()

    @unittest.skipUnless(
        all(
            importlib.util.find_spec(module_name)
            for module_name in (
                "googleapiclient",
                "google_auth_oauthlib",
                "oauthlib",
                "requests",
            )
        ),
        "Google Drive dependencies are not installed",
    )
    def test_drive_dependencies_import_before_oauth_setup(self):
        with patch.object(Path, "is_file", return_value=False):
            with self.assertRaises(WorkflowIntegrationError) as error:
                _drive_service()

        self.assertIn("google_oauth_client.json", str(error.exception))

    def test_deployment_zip_contains_only_allowlisted_application_files(self):
        for relative_name in DEPLOYMENT_FILES:
            path = self.root / relative_name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(f"safe:{relative_name}", encoding="utf-8")
        (self.root / "settings.json").write_text("secret settings", encoding="utf-8")
        (self.root / "google_oauth_client.json").write_text("oauth secret", encoding="utf-8")
        (self.root / "google_drive_token.json").write_text("token", encoding="utf-8")
        private_dir = self.root / "zona_restringida"
        private_dir.mkdir()
        (private_dir / "personas.csv.enc").write_text("encrypted data", encoding="utf-8")
        public_dir = self.root / "zona_publica"
        public_dir.mkdir()
        (public_dir / "hogares.csv").write_text("public data", encoding="utf-8")

        with patch("workflow_integrations.__file__", str(self.root / "workflow_integrations.py")):
            package_path = create_deployment_package()

        self.assertEqual(package_path.name, DEPLOYMENT_PACKAGE_NAME)
        with zipfile.ZipFile(package_path) as package:
            names = set(package.namelist())
            expected = {f"censo_local/{name}" for name in DEPLOYMENT_FILES}
            self.assertEqual(names, expected)
            self.assertIn("safe:settings.json.sample", package.read("censo_local/settings.json.sample").decode())
            self.assertNotIn("censo_local/settings.json", names)
            self.assertFalse(any("google_" in name for name in names))
            self.assertFalse(any("zona_" in name for name in names))


if __name__ == "__main__":
    unittest.main()
