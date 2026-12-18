import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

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

    def request(self, path, payload=None, origin=None, marker="1"):
        data = None if payload is None else json.dumps(payload).encode("utf-8")
        headers = {}
        if data is not None:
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

    def test_only_serves_the_workflow_and_dashboard_pages(self):
        workflow_status, workflow_page = self.request("/")
        dashboard_status, dashboard_page = self.request("/dashboard.html")
        private_file_status, _ = self.request("/settings.json")

        self.assertEqual(workflow_status, 200)
        self.assertIn(b"Ejecutar flujo completo", workflow_page)
        self.assertEqual(dashboard_status, 200)
        self.assertIn(b"leaflet@1.9.4", dashboard_page)
        self.assertEqual(private_file_status, 404)

    def test_rejects_non_local_origin(self):
        status, _ = self.request(
            "/api/run",
            {"confirmOverwrite": True},
            origin="http://example.test",
        )

        self.assertEqual(status, 403)
        self.assertFalse(local_workflow.public_status()["running"])

    def test_requires_custom_header_for_action(self):
        status, _ = self.request(
            "/api/run",
            {"confirmOverwrite": True},
            marker="",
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
