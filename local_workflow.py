import argparse
import ipaddress
import json
import subprocess
import sys
import threading
import time
import webbrowser
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

import requests

from proteccion_datos import cargar_configuracion
from reporte_nna import OUTPUT_NAME as NNA_REPORT_NAME, create_nna_report
from supervision_data import cargar_registros_supervision, filtrar_registros, lista_albergues
from workflow_integrations import (
    DEPLOYMENT_PACKAGE_NAME,
    OUTPUT_NAME as POWER_QUERY_OUTPUT_NAME,
    WorkflowIntegrationError,
    configured_public_directory,
    create_deployment_package,
    create_power_query_workbook,
    deployment_package_path,
    upload_public_csvs,
    upload_workbook_to_drive,
)


ROOT = Path(__file__).resolve().parent
HOST = "127.0.0.1"
PORT = 8765
ORIGIN = f"http://{HOST}:{PORT}"
OUTPUT_NAME = "censo_datos_publicos_unificados.xlsx"
SUPERVISION_CACHE_TTL = 300

STATE_LOCK = threading.Lock()
SUPERVISION_CACHE_LOCK = threading.Lock()
SUPERVISION_CACHE = {
    "records": [],
    "loaded_at": None,
    "expires_at": 0.0,
}
STATE = {
    "running": False,
    "stage": "idle",
    "message": "Listo para ejecutar el flujo local.",
    "started_at": None,
    "finished_at": None,
    "steps": {
        "etl": "pending",
        "drive": "pending",
        "workbook": "pending",
        "workbook_drive": "pending",
        "package": "pending",
        "nna_report": "pending",
    },
    "public_mode": None,
}


class WorkflowStepFailed(Exception):
    def __init__(self, step: str, message: str):
        super().__init__(message)
        self.step = step


def load_config():
    return cargar_configuracion(ROOT / "settings.json")


def configured_public_dir(config) -> Path:
    directory = Path(config.get("dir_zona2_anon", "zona2_dashboard_anon"))
    if not directory.is_absolute():
        directory = ROOT / directory
    return directory.resolve()


def update_state(**changes):
    with STATE_LOCK:
        STATE.update(changes)


def public_status():
    with STATE_LOCK:
        return {**STATE, "steps": dict(STATE["steps"])}


def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def supervision_response(query: str, shelter: str, refresh: bool = False) -> dict:
    with SUPERVISION_CACHE_LOCK:
        if refresh or time.monotonic() >= SUPERVISION_CACHE["expires_at"]:
            configuration = load_config()
            records = cargar_registros_supervision(
                configuration,
                ROOT / "datos_a_descargar.json",
            )
            SUPERVISION_CACHE.update(
                records=records,
                loaded_at=timestamp(),
                expires_at=time.monotonic() + SUPERVISION_CACHE_TTL,
            )
        records = SUPERVISION_CACHE["records"]
        loaded_at = SUPERVISION_CACHE["loaded_at"]

    requires_filter = not query.strip() and not shelter.strip()
    results = [] if requires_filter else filtrar_registros(records, query, shelter)
    return {
        "shelters": lista_albergues(records),
        "results": results,
        "total": len(results),
        "loadedAt": loaded_at,
        "requiresFilter": requires_filter,
    }


def run_step(stage: str, script: str, arguments: list[str], secrets: list[str]):
    update_state(stage=stage, message=f"Ejecutando {stage}…")
    command = [sys.executable, str(ROOT / script), *arguments]
    try:
        result = subprocess.run(
            command,
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise WorkflowStepFailed(stage, f"No se pudo iniciar {script}: {error}") from error

    output = "\n".join(part for part in (result.stdout, result.stderr) if part)
    for secret in secrets:
        if secret:
            output = output.replace(secret, "[REDACTED]")
    if output:
        print(f"[{stage}]\n{output}", flush=True)
    if result.returncode:
        raise WorkflowStepFailed(stage, f"{stage} terminó con código {result.returncode}.")


def run_action(action: str, options: dict):
    labels = {
        "etl": "Descarga y cifrado de datos",
        "drive": "Copia de datos públicos a Google Drive",
        "workbook": "Consolidación en Excel con Power Query",
        "workbook_drive": "Copia del Excel unificado a Google Drive",
        "package": "Paquete de despliegue local",
        "nna_report": "Reporte de niñez y adolescencia",
    }
    try:
        config = load_config()
        if action == "etl":
            secrets = [
                str(config.get(key, ""))
                for key in ("api_token", "secret_salt", "encryption_key")
            ]
            arguments = ["--desvincular-publicos"] if options["unlinked"] else []
            run_step("Descarga y cifrado de datos personales", "censo-emergencia-etl.py", arguments, secrets)
            mode = "desvinculados" if options["unlinked"] else "vinculados"
            with STATE_LOCK:
                steps = dict(STATE["steps"])
                steps.update(
                    etl="done",
                    drive="pending",
                    workbook="pending",
                    workbook_drive="pending",
                    package="pending",
                    nna_report="pending",
                )
                STATE.update(
                    steps=steps,
                    public_mode=mode,
                    running=False,
                    stage="done",
                    message=f"ETL completado. Los datos públicos quedaron {mode}.",
                    finished_at=timestamp(),
                )
            return

        with STATE_LOCK:
            unlinked = STATE["public_mode"] == "desvinculados"
        if action == "drive":
            uploaded = upload_public_csvs(config, unlinked)
            message = f"Se copiaron {len(uploaded)} CSV públicos a la carpeta configurada en Google Drive."
        elif action == "workbook":
            output_path = create_power_query_workbook(config, unlinked)
            message = f"Excel con consultas Power Query creado: {output_path.name}."
        elif action == "workbook_drive":
            uploaded = upload_workbook_to_drive(config)
            message = f"Excel unificado copiado a Google Drive: {', '.join(uploaded)}."
        elif action == "nna_report":
            output_path = create_nna_report(config, unlinked)
            message = f"Reporte de niñez y adolescencia generado: {output_path.name}."
        else:
            output_path = create_deployment_package()
            message = f"Paquete local generado: {output_path.name}."

        with STATE_LOCK:
            steps = dict(STATE["steps"])
            steps[action] = "done"
            STATE.update(
                steps=steps,
                running=False,
                stage="done",
                message=message,
                finished_at=timestamp(),
            )
        return
    except WorkflowStepFailed as error:
        failed_action = action
        message = str(error)
        print(f"Error del flujo: {error}", file=sys.stderr, flush=True)
    except (OSError, ValueError, KeyError, TypeError, ImportError, WorkflowIntegrationError) as error:
        failed_action = action
        message = str(error)
        print(f"Error del flujo local: {error}", file=sys.stderr, flush=True)

    with STATE_LOCK:
        steps = dict(STATE["steps"])
        steps[failed_action] = "error"
        STATE.update(
            steps=steps,
            running=False,
            stage="error",
            message=f"{labels[action]}: {message}",
            finished_at=timestamp(),
        )


class WorkflowHandler(BaseHTTPRequestHandler):
    server_version = "CensoLocalWorkflow/1.0"

    def send_bytes(
        self,
        status: int,
        content_type: str,
        content: bytes,
        extra_headers: dict[str, str] | None = None,
    ):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        for name, value in (extra_headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(content)

    def send_json(self, status: int, payload: dict):
        content = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_bytes(status, "application/json; charset=utf-8", content)

    def validate_local_request(self, require_origin: bool = False) -> bool:
        try:
            client_is_local = ipaddress.ip_address(self.client_address[0]).is_loopback
        except ValueError:
            client_is_local = False
        if not client_is_local or self.headers.get("Host") != f"{HOST}:{PORT}":
            self.send_json(403, {"error": "Solo se aceptan conexiones locales."})
            return False
        if require_origin and self.headers.get("Origin") != ORIGIN:
            self.send_json(403, {"error": "Origen local no válido."})
            return False
        return True

    def do_GET(self):
        if not self.validate_local_request():
            return
        route = urlsplit(self.path).path
        if route in {"/", "/flujo_local.html"}:
            path = ROOT / "dashboard" / "flujo_local.html"
            self.send_bytes(200, "text/html; charset=utf-8", path.read_bytes())
        elif route == "/dashboard.html":
            path = ROOT / "dashboard" / "dashboard.html"
            self.send_bytes(200, "text/html; charset=utf-8", path.read_bytes())
        elif route == "/supervision.html":
            path = ROOT / "dashboard" / "supervision.html"
            self.send_bytes(200, "text/html; charset=utf-8", path.read_bytes())
        elif route == "/api/public-workbook":
            status = public_status()
            if status["steps"]["workbook"] != "done":
                self.send_json(409, {"error": "El Excel todavía no fue generado en este flujo."})
                return
            try:
                path = configured_public_directory(load_config()) / POWER_QUERY_OUTPUT_NAME
                content = path.read_bytes()
            except OSError as error:
                self.send_json(404, {"error": f"No se encontró el Excel generado: {error}"})
                return
            self.send_bytes(
                200,
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                content,
                {"Content-Disposition": f'attachment; filename="{POWER_QUERY_OUTPUT_NAME}"'},
            )
        elif route == "/api/deployment-package":
            status = public_status()
            if status["steps"]["package"] != "done":
                self.send_json(409, {"error": "El paquete de despliegue todavía no fue generado."})
                return
            try:
                content = deployment_package_path().read_bytes()
            except OSError as error:
                self.send_json(404, {"error": f"No se encontró el paquete de despliegue: {error}"})
                return
            self.send_bytes(
                200,
                "application/zip",
                content,
                {"Content-Disposition": f'attachment; filename="{DEPLOYMENT_PACKAGE_NAME}"'},
            )
        elif route == "/api/nna-report":
            status = public_status()
            if status["steps"]["nna_report"] != "done":
                self.send_json(409, {"error": "El reporte NNA todavía no fue generado."})
                return
            try:
                path = configured_public_directory(load_config()) / NNA_REPORT_NAME
                content = path.read_bytes()
            except (OSError, ValueError, KeyError, TypeError) as error:
                self.send_json(404, {"error": f"No se encontró el reporte NNA generado: {error}"})
                return
            self.send_bytes(
                200,
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                content,
                {"Content-Disposition": f'attachment; filename="{NNA_REPORT_NAME}"'},
            )
        elif route == "/api/status":
            self.send_json(200, public_status())
        else:
            self.send_json(404, {"error": "Recurso no encontrado."})

    def handle_supervision_search(self):
        if self.headers.get("Content-Type", "").split(";", 1)[0].strip().lower() != "application/json":
            self.send_json(415, {"error": "Se requiere una solicitud JSON."})
            return
        if self.headers.get("X-Local-Workflow") != "1":
            self.send_json(403, {"error": "Solicitud local no válida."})
            return
        try:
            content_length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            content_length = 0
        if content_length <= 0 or content_length > 4096:
            self.send_json(400, {"error": "Tamaño de solicitud no válido."})
            return
        try:
            payload = json.loads(self.rfile.read(content_length))
        except (json.JSONDecodeError, UnicodeDecodeError):
            self.send_json(400, {"error": "JSON no válido."})
            return
        if not isinstance(payload, dict) or set(payload) != {"query", "shelter", "refresh"}:
            self.send_json(400, {"error": "Solicitud no válida."})
            return
        query = payload["query"]
        shelter = payload["shelter"]
        refresh = payload["refresh"]
        if (
            not isinstance(query, str)
            or len(query) > 100
            or not isinstance(shelter, str)
            or len(shelter) > 200
            or not isinstance(refresh, bool)
        ):
            self.send_json(400, {"error": "Los filtros no son válidos."})
            return
        try:
            response = supervision_response(query, shelter, refresh)
        except (OSError, KeyError, TypeError, ValueError, requests.RequestException) as error:
            self.send_json(502, {"error": f"No se pudieron cargar los datos de Kobo: {error}"})
            return
        self.send_json(200, response)

    def read_json_payload(self, maximum: int):
        if self.headers.get("Content-Type", "").split(";", 1)[0].strip().lower() != "application/json":
            self.send_json(415, {"error": "Se requiere una solicitud JSON."})
            return None
        if self.headers.get("X-Local-Workflow") != "1":
            self.send_json(403, {"error": "Solicitud local no válida."})
            return None
        try:
            content_length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            content_length = 0
        if content_length <= 0 or content_length > maximum:
            self.send_json(400, {"error": "Tamaño de solicitud no válido."})
            return None
        try:
            payload = json.loads(self.rfile.read(content_length))
        except (json.JSONDecodeError, UnicodeDecodeError):
            self.send_json(400, {"error": "JSON no válido."})
            return None
        if not isinstance(payload, dict):
            self.send_json(400, {"error": "Solicitud no válida."})
            return None
        return payload

    def handle_workflow_action(self, route: str):
        routes = {
            "/api/run-etl": "etl",
            "/api/upload-drive": "drive",
            "/api/create-workbook": "workbook",
            "/api/upload-workbook": "workbook_drive",
            "/api/create-deployment-package": "package",
            "/api/create-nna-report": "nna_report",
        }
        action = routes.get(route)
        if action is None:
            self.send_json(404, {"error": "Recurso no encontrado."})
            return
        payload = self.read_json_payload(512)
        if payload is None:
            return
        if action == "etl":
            if set(payload) != {"unlinked"} or not isinstance(payload["unlinked"], bool):
                self.send_json(400, {"error": "La opción de desvinculación debe ser booleana."})
                return
            options = {"unlinked": payload["unlinked"]}
        elif action == "workbook":
            if (
                set(payload) != {"unlinked", "confirmOverwrite"}
                or not isinstance(payload["unlinked"], bool)
                or not isinstance(payload["confirmOverwrite"], bool)
            ):
                self.send_json(400, {"error": "Las opciones del libro no son válidas."})
                return
            options = {
                "unlinked": payload["unlinked"],
                "confirmOverwrite": payload["confirmOverwrite"],
            }
            try:
                output_path = configured_public_directory(load_config()) / OUTPUT_NAME
            except (OSError, ValueError, KeyError, TypeError) as error:
                self.send_json(500, {"error": f"No se pudo leer la configuración local: {error}"})
                return
            if output_path.exists() and not payload["confirmOverwrite"]:
                self.send_json(
                    409,
                    {"error": "El Excel unificado ya existe y debe confirmarse su reemplazo."},
                )
                return
        elif action in {"drive", "workbook_drive"}:
            if set(payload) != {"unlinked"} or not isinstance(payload["unlinked"], bool):
                self.send_json(400, {"error": "La opción de desvinculación debe ser booleana."})
                return
            options = {"unlinked": payload["unlinked"]}
        elif action == "package":
            if payload:
                self.send_json(400, {"error": "El paquete no admite opciones."})
                return
            options = {}
        elif action == "nna_report":
            if payload:
                self.send_json(400, {"error": "El reporte NNA no admite opciones."})
                return
            options = {}
        else:
            self.send_json(404, {"error": "Recurso no encontrado."})
            return

        with STATE_LOCK:
            prerequisites = {
                "drive": ("etl", "Primero completa el paso de descarga y cifrado."),
                "workbook": ("drive", "Primero completa la copia de CSV públicos a Drive."),
                "workbook_drive": ("workbook", "Primero crea el Excel unificado."),
                "package": ("workbook_drive", "Primero copia el Excel unificado a Drive."),
                "nna_report": ("workbook", "Primero crea el Excel unificado."),
            }
            prerequisite = prerequisites.get(action)
            if prerequisite and STATE["steps"][prerequisite[0]] != "done":
                self.send_json(409, {"error": prerequisite[1]})
                return
            if (
                action in {"drive", "workbook", "workbook_drive"}
                and STATE["public_mode"] != (
                    "desvinculados" if options["unlinked"] else "vinculados"
                )
            ):
                self.send_json(
                    409,
                    {"error": "El modo elegido cambió. Vuelve a ejecutar el ETL con esa opción."},
                )
                return
            if STATE["running"]:
                self.send_json(409, {"error": "Ya hay un flujo local en ejecución."})
                return
            steps = dict(STATE["steps"])
            steps[action] = "running"
            if action == "etl":
                steps.update(
                    drive="pending",
                    workbook="pending",
                    workbook_drive="pending",
                    package="pending",
                    nna_report="pending",
                )
            elif action == "workbook":
                steps["nna_report"] = "pending"
            STATE.update(
                steps=steps,
                running=True,
                stage=action,
                message=f"Iniciando {action}…",
                started_at=timestamp(),
                finished_at=None,
            )
            if action == "etl":
                STATE["public_mode"] = None
        worker = threading.Thread(
            target=run_action,
            args=(action, options),
            name=f"workflow-{action}",
        )
        worker.start()
        self.send_json(202, {"message": "Operación local iniciada."})

    def do_POST(self):
        if not self.validate_local_request(require_origin=True):
            return
        route = urlsplit(self.path).path
        if route == "/api/supervision/search":
            self.handle_supervision_search()
            return
        self.handle_workflow_action(route)

    def log_message(self, format_string: str, *args):
        print(f"[HTTP] {self.address_string()} {format_string % args}")


def main(argv: list[str] | None = None):
    parser = argparse.ArgumentParser(description="Inicia las interfaces locales del censo.")
    parser.add_argument(
        "--page",
        choices=("workflow", "supervision"),
        default="workflow",
        help="Interfaz que se abre al iniciar.",
    )
    args = parser.parse_args(argv)
    page = "/" if args.page == "workflow" else "/supervision.html"
    try:
        server = ThreadingHTTPServer((HOST, PORT), WorkflowHandler)
    except OSError as error:
        print(f"No se pudo iniciar el servicio en {ORIGIN}: {error}", file=sys.stderr)
        return 1
    print(f"Interfaz local: {ORIGIN}{page}", flush=True)
    print("El servidor escucha solo en 127.0.0.1. Pulsa Ctrl+C para detenerlo.", flush=True)
    webbrowser.open(f"{ORIGIN}{page}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nCerrando el servidor local.", flush=True)
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
