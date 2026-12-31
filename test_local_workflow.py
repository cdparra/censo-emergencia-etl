import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

import local_workflow


class LocalWorkflowServerTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.output_dir = Path(self.temporary.name)
        (self.output_dir / local_workflow.OUTPUT_NAME).write_text(
            "existing workbook",
            encoding="utf-8",
        )
        self.original_port = local_workflow.PORT
        self.original_origin = local_workflow.ORIGIN
        self.original_config_loader = local_workflow.load_config
        self.original_state = local_workflow.public_status()
        local_workflow.load_config = lambda: {"dir_zona2_anon": str(self.output_dir)}

        self.server = local_workflow.ThreadingHTTPServer(
            (local_workflow.HOST, 0),
            local_workflow.WorkflowHandler,
        )
        local_workflow.PORT = self.server.server_port
        local_workflow.ORIGIN = f"http://{local_workflow.HOST}:{local_workflow.PORT}"
        self.base_url = local_workflow.ORIGIN
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        local_workflow.update_state(
            running=False,
            stage="idle",
            message="Listo para ejecutar el flujo local.",
            started_at=None,
            finished_at=None,
            steps={
                "etl": "pending",
                "drive": "pending",
                "workbook": "pending",
                "workbook_drive": "pending",
                "package": "pending",
                "nna_report": "pending",
            },
            public_mode=None,
        )

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        local_workflow.load_config = self.original_config_loader
        local_workflow.PORT = self.original_port
        local_workflow.ORIGIN = self.original_origin
        local_workflow.update_state(**self.original_state)
        self.temporary.cleanup()

    def request(self, path, payload=None, origin=None, marker="1", body=None):
        data = body
        if data is None and payload is not None:
            data = json.dumps(payload).encode("utf-8")
        headers = {}
        if payload is not None or body is not None:
            headers = {
                "Content-Type": "application/json",
                "Origin": origin or self.base_url,
                "X-Local-Workflow": marker,
            }
        request = urllib.request.Request(
            f"{self.base_url}{path}",
            data=data,
            headers=headers,
        )
        try:
            response = urllib.request.urlopen(request, timeout=5)
        except urllib.error.HTTPError as error:
            response = error
        return response.code, response.read()

    def test_serves_local_interfaces_and_supervision_page(self):
        workflow_status, workflow_page = self.request("/")
        dashboard_status, dashboard_page = self.request("/dashboard.html")
        supervision_status, supervision_page = self.request("/supervision.html")
        private_file_status, _ = self.request("/settings.json")
        workbook_status, _ = self.request("/api/public-workbook")

        self.assertEqual(workflow_status, 200)
        self.assertIn(b"Desvincular los identificadores p", workflow_page)
        self.assertIn(b"Copiar CSV p", workflow_page)
        self.assertIn(b"Power Query", workflow_page)
        self.assertIn(b"Copiar Excel a Drive", workflow_page)
        self.assertIn(b"Generar ZIP de despliegue", workflow_page)
        self.assertIn(b"Generar reporte NNA", workflow_page)
        self.assertIn(b"state.steps.workbook === \"done\"", workflow_page)
        self.assertEqual(dashboard_status, 200)
        self.assertIn(b"leaflet@1.9.4", dashboard_page)
        self.assertEqual(supervision_status, 200)
        self.assertIn(b"Servidor local Python", supervision_page)
        self.assertEqual(private_file_status, 404)
        self.assertEqual(workbook_status, 409)

    def test_supervision_search_returns_only_the_filtered_payload(self):
        expected = {
            "shelters": ["Centro"],
            "results": [
                {
                    "submitted_at": "2026-12-18T10:00:00Z",
                    "enumerator": "Ana",
                    "phone": "0981123456",
                    "shelter": "Centro",
                    "housing_numbers": ["12"],
                    "form": "Formulario 01",
                }
            ],
            "total": 1,
            "loadedAt": "2026-12-18T10:01:00+00:00",
            "requiresFilter": False,
        }
        with patch(
            "local_workflow.supervision_response",
            return_value=expected,
        ):
            status, body = self.request(
                "/api/supervision/search",
                {"query": "Ana", "shelter": "Centro", "refresh": False},
            )

        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), expected)

    def test_supervision_search_requires_local_origin_and_custom_header(self):
        status_origin, _ = self.request(
            "/api/supervision/search",
            {"query": "Ana", "shelter": "", "refresh": False},
            origin="http://example.test",
            body=b"",
        )
        status_header, _ = self.request(
            "/api/supervision/search",
            {"query": "Ana", "shelter": "", "refresh": False},
            marker="",
            body=b"",
        )

        self.assertEqual(status_origin, 403)
        self.assertEqual(status_header, 403)

    def test_rejects_non_local_origin(self):
        status, _ = self.request(
            "/api/run-etl",
            {"unlinked": True},
            origin="http://example.test",
            body=b"",
        )

        self.assertEqual(status, 403)
        self.assertFalse(local_workflow.public_status()["running"])

    def test_requires_custom_header_for_action(self):
        status, _ = self.request(
            "/api/run-etl",
            {"unlinked": True},
            marker="",
            body=b"",
        )

        self.assertEqual(status, 403)
        self.assertFalse(local_workflow.public_status()["running"])

    def test_requires_confirmation_before_replacing_existing_workbook(self):
        local_workflow.update_state(
            steps={"etl": "done", "drive": "done", "workbook": "pending"},
            public_mode="desvinculados",
        )
        status, body = self.request(
            "/api/create-workbook",
            {"unlinked": True, "confirmOverwrite": False},
        )

        self.assertEqual(status, 409)
        self.assertIn("confirmarse", json.loads(body)["error"])
        self.assertFalse(local_workflow.public_status()["running"])
        self.assertEqual(
            (self.output_dir / local_workflow.OUTPUT_NAME).read_text(encoding="utf-8"),
            "existing workbook",
        )

    def test_requires_etl_before_drive_or_excel_steps(self):
        drive_status, _ = self.request("/api/upload-drive", {"unlinked": True})
        workbook_status, _ = self.request(
            "/api/create-workbook",
            {"unlinked": True, "confirmOverwrite": True},
        )
        workbook_drive_status, _ = self.request(
            "/api/upload-workbook",
            {"unlinked": True},
        )
        package_status, _ = self.request("/api/create-deployment-package", {})

        self.assertEqual(drive_status, 409)
        self.assertEqual(workbook_status, 409)
        self.assertEqual(workbook_drive_status, 409)
        self.assertEqual(package_status, 409)
        self.assertFalse(local_workflow.public_status()["running"])

    def test_requires_drive_upload_before_workbook_creation(self):
        local_workflow.update_state(
            steps={"etl": "done", "drive": "pending", "workbook": "pending"},
            public_mode="desvinculados",
        )
        status, body = self.request(
            "/api/create-workbook",
            {"unlinked": True, "confirmOverwrite": True},
        )

        self.assertEqual(status, 409)
        self.assertIn("copia de CSV públicos", json.loads(body)["error"])

    def test_requires_workbook_before_uploading_it_to_drive(self):
        local_workflow.update_state(
            steps={
                "etl": "done",
                "drive": "done",
                "workbook": "pending",
                "workbook_drive": "pending",
                "package": "pending",
            },
            public_mode="desvinculados",
        )
        status, body = self.request("/api/upload-workbook", {"unlinked": True})

        self.assertEqual(status, 409)
        self.assertIn("crea el Excel unificado", json.loads(body)["error"])

    def test_requires_drive_workbook_copy_before_package_creation(self):
        local_workflow.update_state(
            steps={
                "etl": "done",
                "drive": "done",
                "workbook": "done",
                "workbook_drive": "pending",
                "package": "pending",
            },
            public_mode="desvinculados",
        )
        status, body = self.request("/api/create-deployment-package", {})

        self.assertEqual(status, 409)
        self.assertIn("copia el Excel unificado", json.loads(body)["error"])

    def test_deployment_package_action_starts_after_workbook_copy(self):
        called = threading.Event()
        local_workflow.update_state(
            steps={
                "etl": "done",
                "drive": "done",
                "workbook": "done",
                "workbook_drive": "done",
                "package": "pending",
            },
            public_mode="desvinculados",
        )

        with patch("local_workflow.run_action", side_effect=lambda *args: called.set()) as action:
            status, body = self.request("/api/create-deployment-package", {})
            self.assertTrue(called.wait(timeout=2))

        self.assertEqual(status, 202)
        self.assertEqual(json.loads(body)["message"], "Operación local iniciada.")
        action.assert_called_once_with("package", {})
        self.assertEqual(local_workflow.public_status()["steps"]["package"], "running")

    def test_nna_report_action_starts_after_workbook_without_drive_copy(self):
        called = threading.Event()
        local_workflow.update_state(
            steps={
                "etl": "done",
                "drive": "done",
                "workbook": "done",
                "workbook_drive": "pending",
                "package": "pending",
                "nna_report": "pending",
            },
            public_mode="desvinculados",
        )

        with patch(
            "local_workflow.run_action",
            side_effect=lambda *args: called.set(),
        ) as action:
            status, body = self.request("/api/create-nna-report", {})
            self.assertTrue(called.wait(timeout=2))

        self.assertEqual(status, 202)
        self.assertEqual(json.loads(body)["message"], "Operación local iniciada.")
        action.assert_called_once_with("nna_report", {})
        self.assertEqual(local_workflow.public_status()["steps"]["nna_report"], "running")

    def test_successful_package_action_finishes_without_error(self):
        package_path = self.output_dir / "censo_local_despliegue.zip"
        local_workflow.update_state(
            running=True,
            steps={
                "etl": "done",
                "drive": "done",
                "workbook": "done",
                "workbook_drive": "done",
                "package": "running",
            },
            public_mode="desvinculados",
        )

        with patch(
            "local_workflow.create_deployment_package",
            return_value=package_path,
        ) as create_package:
            local_workflow.run_action("package", {})

        create_package.assert_called_once_with()
        status = local_workflow.public_status()
        self.assertEqual(status["steps"]["package"], "done")
        self.assertEqual(status["stage"], "done")
        self.assertFalse(status["running"])

    def test_successful_nna_report_action_finishes_without_drive_copy(self):
        report_path = self.output_dir / local_workflow.NNA_REPORT_NAME
        local_workflow.update_state(
            running=True,
            steps={
                "etl": "done",
                "drive": "done",
                "workbook": "done",
                "workbook_drive": "pending",
                "package": "pending",
                "nna_report": "running",
            },
            public_mode="desvinculados",
        )

        with patch(
            "local_workflow.create_nna_report",
            return_value=report_path,
        ) as create_report:
            local_workflow.run_action("nna_report", {})

        create_report.assert_called_once_with(
            {"dir_zona2_anon": str(self.output_dir)},
            True,
        )
        status = local_workflow.public_status()
        self.assertEqual(status["steps"]["nna_report"], "done")
        self.assertEqual(status["stage"], "done")
        self.assertFalse(status["running"])

    def test_requires_downstream_actions_to_use_the_etl_linkage_mode(self):
        local_workflow.update_state(
            steps={"etl": "done", "drive": "pending", "workbook": "pending"},
            public_mode="desvinculados",
        )
        drive_status, body = self.request("/api/upload-drive", {"unlinked": False})

        self.assertEqual(drive_status, 409)
        self.assertIn("Vuelve a ejecutar el ETL", json.loads(body)["error"])

    def test_etl_action_requires_a_boolean_linkage_choice(self):
        status, _ = self.request("/api/run-etl", {"unlinked": "yes"})

        self.assertEqual(status, 400)
        self.assertFalse(local_workflow.public_status()["running"])

    def test_etl_action_starts_with_selected_unlinked_mode(self):
        called = threading.Event()

        def record_action(action, options):
            called.set()

        with patch("local_workflow.run_action", side_effect=record_action) as run_action:
            status, body = self.request("/api/run-etl", {"unlinked": True})
            self.assertTrue(called.wait(timeout=2))

        self.assertEqual(status, 202)
        self.assertEqual(json.loads(body)["message"], "Operación local iniciada.")
        run_action.assert_called_once_with("etl", {"unlinked": True})
        self.assertEqual(local_workflow.public_status()["steps"]["etl"], "running")

    def test_serves_generated_workbook_only_after_workbook_step(self):
        local_workflow.update_state(
            steps={
                "etl": "done",
                "drive": "done",
                "workbook": "done",
                "workbook_drive": "done",
                "package": "done",
            },
            public_mode="desvinculados",
        )

        status, content = self.request("/api/public-workbook")

        self.assertEqual(status, 200)
        self.assertEqual(content, b"existing workbook")

    def test_serves_deployment_package_only_after_package_step(self):
        package_path = self.output_dir / "deployment.zip"
        package_path.write_bytes(b"deployment package")
        with patch("local_workflow.deployment_package_path", return_value=package_path):
            pending_status, _ = self.request("/api/deployment-package")
            local_workflow.update_state(
                steps={
                    "etl": "done",
                    "drive": "done",
                    "workbook": "done",
                    "workbook_drive": "done",
                    "package": "done",
                },
                public_mode="desvinculados",
            )
            package_status, content = self.request("/api/deployment-package")

        self.assertEqual(pending_status, 409)
        self.assertEqual(package_status, 200)
        self.assertEqual(content, b"deployment package")

    def test_serves_nna_report_only_after_report_step(self):
        report_path = self.output_dir / local_workflow.NNA_REPORT_NAME
        report_path.write_bytes(b"nna report")
        local_workflow.update_state(
            steps={
                "etl": "done",
                "drive": "done",
                "workbook": "done",
                "workbook_drive": "pending",
                "package": "pending",
                "nna_report": "pending",
            },
            public_mode="desvinculados",
        )

        pending_status, _ = self.request("/api/nna-report")
        local_workflow.update_state(
            steps={
                "etl": "done",
                "drive": "done",
                "workbook": "done",
                "workbook_drive": "pending",
                "package": "pending",
                "nna_report": "done",
            },
            public_mode="desvinculados",
        )
        report_status, content = self.request("/api/nna-report")

        self.assertEqual(pending_status, 409)
        self.assertEqual(report_status, 200)
        self.assertEqual(content, b"nna report")


if __name__ == "__main__":
    unittest.main()
