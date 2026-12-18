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
from supervision_data import cargar_registros_supervision, filtrar_registros, lista_albergues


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
        return dict(STATE)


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


def run_workflow():
    update_state(
        running=True,
        stage="etl",
        message="Iniciando extracción y anonimización…",
        started_at=timestamp(),
        finished_at=None,
    )
    try:
        config = load_config()
        secrets = [
            str(config.get(key, ""))
            for key in ("api_token", "secret_salt", "encryption_key")
        ]
        public_dir = configured_public_dir(config)
        unlinked_dir = public_dir / "desvinculados"
        run_step(
            "Extracción y anonimización",
            "censo-emergencia-etl.py",
            ["--desvincular-publicos"],
            secrets,
        )
        run_step(
            "Consolidación en Excel",
            "combinar_bases_publicas.py",
            [
                "--input-dir",
                str(unlinked_dir),
                "--output",
                str(public_dir / OUTPUT_NAME),
                "--format",
                "excel",
                "--overwrite",
            ],
            secrets,
        )
    except WorkflowStepFailed as error:
        update_state(
            running=False,
            stage="error",
            message=str(error),
            finished_at=timestamp(),
        )
        print(f"Error del flujo: {error}", file=sys.stderr, flush=True)
        return
    except (OSError, ValueError, KeyError, TypeError) as error:
        update_state(
            running=False,
            stage="error",
            message=f"No se pudo preparar el flujo local: {error}",
            finished_at=timestamp(),
        )
        print(f"Error del flujo local: {error}", file=sys.stderr, flush=True)
        return

    update_state(
        running=False,
        stage="done",
        message="Flujo completado. Los CSV públicos y el Excel unificado fueron actualizados.",
        finished_at=timestamp(),
    )


class WorkflowHandler(BaseHTTPRequestHandler):
    server_version = "CensoLocalWorkflow/1.0"

    def send_bytes(self, status: int, content_type: str, content: bytes):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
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

    def do_POST(self):
        if not self.validate_local_request(require_origin=True):
            return
        route = urlsplit(self.path).path
        if route == "/api/supervision/search":
            self.handle_supervision_search()
            return
        if route != "/api/run":
            self.send_json(404, {"error": "Recurso no encontrado."})
            return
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
        if content_length <= 0 or content_length > 512:
            self.send_json(400, {"error": "Tamaño de solicitud no válido."})
            return
        try:
            payload = json.loads(self.rfile.read(content_length))
        except (json.JSONDecodeError, UnicodeDecodeError):
            self.send_json(400, {"error": "JSON no válido."})
            return
        if not isinstance(payload, dict) or set(payload) != {"confirmOverwrite"}:
            self.send_json(400, {"error": "Solicitud no válida."})
            return
        if not isinstance(payload["confirmOverwrite"], bool):
            self.send_json(400, {"error": "La confirmación debe ser booleana."})
            return

        try:
            output_path = configured_public_dir(load_config()) / OUTPUT_NAME
        except (OSError, ValueError, KeyError, TypeError) as error:
            self.send_json(500, {"error": f"No se pudo leer la configuración local: {error}"})
            return
        if output_path.exists() and not payload["confirmOverwrite"]:
            self.send_json(
                409,
                {"error": "El Excel unificado ya existe y debe confirmarse su reemplazo."},
            )
            return

        with STATE_LOCK:
            if STATE["running"]:
                self.send_json(409, {"error": "Ya hay un flujo local en ejecución."})
                return
            STATE.update(
                running=True,
                stage="starting",
                message="Preparando el flujo local…",
                started_at=timestamp(),
                finished_at=None,
            )
        worker = threading.Thread(target=run_workflow, name="workflow-local")
        worker.start()
        self.send_json(202, {"message": "Flujo local iniciado."})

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
