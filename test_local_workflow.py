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
        )

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        local_workflow.load_config = self.original_config_loader
        local_workflow.PORT = self.original_port
        local_workflow.ORIGIN = self.original_origin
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

        self.assertEqual(workflow_status, 200)
        self.assertIn(b"Ejecutar flujo completo", workflow_page)
        self.assertEqual(dashboard_status, 200)
        self.assertIn(b"leaflet@1.9.4", dashboard_page)
        self.assertEqual(supervision_status, 200)
        self.assertIn(b"Servidor local Python", supervision_page)
        self.assertEqual(private_file_status, 404)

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
            "/api/run",
            {"confirmOverwrite": True},
            origin="http://example.test",
            body=b"",
        )

        self.assertEqual(status, 403)
        self.assertFalse(local_workflow.public_status()["running"])

    def test_requires_custom_header_for_action(self):
        status, _ = self.request(
            "/api/run",
            {"confirmOverwrite": True},
            marker="",
            body=b"",
        )

        self.assertEqual(status, 403)
        self.assertFalse(local_workflow.public_status()["running"])

    def test_requires_confirmation_before_replacing_existing_workbook(self):
        status, body = self.request(
            "/api/run",
            {"confirmOverwrite": False},
        )

        self.assertEqual(status, 409)
        self.assertIn("confirmarse", json.loads(body)["error"])
        self.assertFalse(local_workflow.public_status()["running"])
        self.assertEqual(
            (self.output_dir / local_workflow.OUTPUT_NAME).read_text(encoding="utf-8"),
            "existing workbook",
        )


if __name__ == "__main__":
    unittest.main()
