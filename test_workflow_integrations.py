import importlib.util
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from workflow_integrations import (
    WorkflowIntegrationError,
    _drive_service,
    build_power_query_formula,
    public_csv_files,
    upload_public_csvs,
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


if __name__ == "__main__":
    unittest.main()
