import os
import re
import tempfile
import zipfile
from pathlib import Path

TABLES = (
    ("hogares", "households_filename"),
    ("familias", "families_filename"),
    ("personas", "people_filename"),
)
DRIVE_SCOPE = "https://www.googleapis.com/auth/drive"
OUTPUT_NAME = "censo_datos_publicos_unificados.xlsx"
DEPLOYMENT_PACKAGE_NAME = "censo_local_despliegue.zip"
DEPLOYMENT_FILES = (
    "README.md",
    "LICENSE",
    "requirements.txt",
    "settings.json.sample",
    "datos_a_descargar.json",
    "censo-emergencia-etl.py",
    "etl_censo.py",
    "claves_publicas.py",
    "combinar_bases_publicas.py",
    "desencriptar_pii.py",
    "proteccion_datos.py",
    "supervision_data.py",
    "reporte_nna.py",
    "refugios_otros.json",
    "refugios_unificados.json",
    "local_workflow.py",
    "workflow_integrations.py",
    "iniciar_flujo_local.bat",
    "iniciar_supervision.bat",
    "dashboard/dashboard.html",
    "dashboard/flujo_local.html",
    "dashboard/supervision.html",
    "dashboard/README.md",
    "PowerQuery/ConfiguracionFuentes.m",
    "PowerQuery/Familias.m",
    "PowerQuery/fxTablaPublica.m",
    "PowerQuery/Hogares.m",
    "PowerQuery/Personas.m",
)


class WorkflowIntegrationError(Exception):
    pass


def _configured_path(config: dict, key: str, default: str) -> Path:
    path = Path(config.get(key, default))
    if not path.is_absolute():
        path = Path(__file__).resolve().parent / path
    return path.resolve()


def _base_name(config: dict, key: str, default: str) -> str:
    value = config.get(key, default)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"'{key}' debe ser un nombre de archivo válido.")
    value = value.strip()
    if Path(value).name != value or Path(value).suffix:
        raise ValueError(f"'{key}' debe ser un nombre base, sin directorios ni extensión.")
    return re.sub(r"_\d+$", "", value)


def public_csv_files(config: dict, unlinked: bool) -> tuple[Path, dict[str, list[Path]]]:
    public_dir = _configured_path(config, "dir_zona2_anon", "zona_publica")
    source_dir = public_dir / "desvinculados" if unlinked else public_dir
    if not source_dir.is_dir():
        raise FileNotFoundError(f"No existe la carpeta de datos públicos: {source_dir}")

    files_by_table = {}
    for table, config_key in TABLES:
        base_name = _base_name(config, config_key, table)
        consolidated = source_dir / f"{base_name}.csv"
        if consolidated.is_file():
            files = [consolidated]
        else:
            pattern = re.compile(rf"{re.escape(base_name)}_\d+\.csv", re.IGNORECASE)
            files = sorted(
                path for path in source_dir.glob("*.csv")
                if pattern.fullmatch(path.name)
            )
        if not files:
            raise FileNotFoundError(
                f"No se encontraron CSV públicos de {table} en {source_dir}."
            )
        files_by_table[table] = files
    return source_dir, files_by_table


def build_power_query_formula(source_dir: Path, table: str, base_name: str) -> str:
    folder = str(source_dir).replace('"', '""')
    base = base_name.replace('"', '""')
    consolidated_name = f"{base}.csv".replace('"', '""')
    digits = ", ".join(f'"{digit}"' for digit in "0123456789")
    return f'''let
    Source = Folder.Contents("{folder}"),
    CsvFiles = Table.SelectRows(
        Source,
        each
            let
                FileName = Text.Lower([Name]),
                NumberedSuffix =
                    if Text.StartsWith(FileName, Text.Lower("{base}_"))
                        and Text.EndsWith(FileName, ".csv") then
                        Text.BeforeDelimiter(
                            Text.AfterDelimiter(FileName, Text.Lower("{base}_")),
                            ".csv"
                        )
                    else
                        ""
            in
                Text.Lower([Extension]) = ".csv"
                    and (
                        FileName = Text.Lower("{consolidated_name}")
                        or (
                            NumberedSuffix <> ""
                            and Text.Length(Text.Select(NumberedSuffix, {{{digits}}}))
                                = Text.Length(NumberedSuffix)
                        )
                    )
    ),
    Consolidated = Table.SelectRows(
        CsvFiles,
        each Text.Lower([Name]) = Text.Lower("{consolidated_name}")
    ),
    Selected = if Table.RowCount(Consolidated) > 0 then Consolidated else CsvFiles,
    Sorted = Table.Sort(Selected, {{{{"Name", Order.Ascending}}}}),
    Tables = List.Transform(
        Sorted[Content],
        each Table.PromoteHeaders(
            Csv.Document(
                _,
                [Delimiter = ",", Encoding = 65001, QuoteStyle = QuoteStyle.Csv]
            ),
            [PromoteAllScalars = true]
        )
    ),
    ExpectedHeaders = Table.ColumnNames(Tables{{0}}),
    ConsistentHeaders = List.AllTrue(
        List.Transform(Tables, each Table.ColumnNames(_) = ExpectedHeaders)
    ),
    Result =
        if Table.IsEmpty(Selected) then
            error Error.Record(
                "ArchivosNoEncontrados",
                "No se encontraron archivos CSV para la tabla {table}.",
                [Tabla = "{table}"]
            )
        else if ConsistentHeaders then
            Table.Combine(Tables)
        else
            error Error.Record(
                "EsquemaInconsistente",
                "Los CSV de la misma tabla tienen encabezados diferentes.",
                [Tabla = "{table}"]
            )
in
    Result'''


def create_power_query_workbook(config: dict, unlinked: bool) -> Path:
    source_dir, _ = public_csv_files(config, unlinked)
    public_dir = _configured_path(config, "dir_zona2_anon", "zona_publica")
    output_path = public_dir / OUTPUT_NAME
    output_path.parent.mkdir(parents=True, exist_ok=True)

    try:
        import pythoncom
        import pywintypes
        import win32com.client
    except ImportError as error:
        raise WorkflowIntegrationError(
            "La creación del Excel con Power Query requiere pywin32 y Microsoft Excel "
            "instalado en este equipo. Instala las dependencias del proyecto y vuelve a intentar."
        ) from error

    formulas = {
        table: build_power_query_formula(
            source_dir,
            table,
            _base_name(config, config_key, table),
        )
        for table, config_key in TABLES
    }

    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f"{output_path.stem}.",
        suffix=".xlsx",
        dir=output_path.parent,
    )
    os.close(descriptor)
    temporary_path = Path(temporary_name)
    temporary_path.unlink()

    excel = None
    workbook = None
    com_initialized = False
    try:
        pythoncom.CoInitialize()
        com_initialized = True
        excel = win32com.client.DispatchEx("Excel.Application")
        excel.Visible = False
        excel.DisplayAlerts = False
        excel.AskToUpdateLinks = False
        workbook = excel.Workbooks.Add()

        while workbook.Worksheets.Count < len(TABLES):
            workbook.Worksheets.Add()
        while workbook.Worksheets.Count > len(TABLES):
            workbook.Worksheets(workbook.Worksheets.Count).Delete()

        for index, (table, _) in enumerate(TABLES, start=1):
            worksheet = workbook.Worksheets(index)
            worksheet.Name = table.capitalize()
            query_name = table.capitalize()
            workbook.Queries.Add(Name=query_name, Formula=formulas[table])
            connection_string = (
                "OLEDB;Provider=Microsoft.Mashup.OleDb.1;"
                f"Data Source=$Workbook$;Location={query_name};Extended Properties=\"\""
            )
            table_object = worksheet.ListObjects.Add(
                0,
                [connection_string],
                True,
                1,
                worksheet.Range("A1"),
            )
            table_object.Name = f"tbl_{table}"
            query_table = table_object.QueryTable
            query_table.CommandType = 2
            query_table.CommandText = [f"SELECT * FROM [{query_name}]"]
            query_table.BackgroundQuery = False
            query_table.Refresh(False)
            worksheet.Columns.AutoFit()

        workbook.SaveAs(str(temporary_path), FileFormat=51)
        workbook.Close(SaveChanges=False)
        workbook = None
        excel.Quit()
        excel = None
        os.replace(temporary_path, output_path)
    except pywintypes.com_error as error:
        raise WorkflowIntegrationError(
            f"Excel no pudo crear o refrescar el libro con Power Query: {error}"
        ) from error
    finally:
        if workbook is not None:
            workbook.Close(SaveChanges=False)
        if excel is not None:
            excel.Quit()
        if com_initialized:
            pythoncom.CoUninitialize()
        if temporary_path.exists():
            temporary_path.unlink()

    return output_path


def _drive_service():
    try:
        from google.auth.exceptions import GoogleAuthError
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from google_auth_oauthlib.flow import InstalledAppFlow
        from googleapiclient.discovery import build
        from googleapiclient.errors import HttpError
        from googleapiclient.http import MediaFileUpload
        from oauthlib.oauth2.rfc6749.errors import OAuth2Error
        from requests.exceptions import RequestException
    except ImportError as error:
        raise WorkflowIntegrationError(
            "La copia a Google Drive requiere google-api-python-client, "
            "google-auth y google-auth-oauthlib. Instala las dependencias del proyecto."
        ) from error

    root = Path(__file__).resolve().parent
    client_file = root / "google_oauth_client.json"
    token_file = root / "google_drive_token.json"
    try:
        credentials = None
        if token_file.is_file():
            credentials = Credentials.from_authorized_user_file(str(token_file), [DRIVE_SCOPE])
        if credentials and credentials.expired and credentials.refresh_token:
            credentials.refresh(Request())
        if not credentials or not credentials.valid or not credentials.has_scopes([DRIVE_SCOPE]):
            if not client_file.is_file():
                raise FileNotFoundError(
                    "Falta google_oauth_client.json. Configura un cliente OAuth de tipo "
                    "'Aplicación de escritorio' de Google Cloud en la carpeta del proyecto."
                )
            flow = InstalledAppFlow.from_client_secrets_file(str(client_file), [DRIVE_SCOPE])
            credentials = flow.run_local_server(port=0)
        token_file.write_text(credentials.to_json(), encoding="utf-8")
        service = build("drive", "v3", credentials=credentials, cache_discovery=False)
    except (GoogleAuthError, OAuth2Error, RequestException, OSError) as error:
        raise WorkflowIntegrationError(
            f"No se pudo autorizar o conectar con Google Drive: {error}"
        ) from error
    return service, MediaFileUpload, HttpError, GoogleAuthError


def _validated_drive_folder_id(config: dict) -> str:
    folder_id = config.get("google_drive_folder_id")
    if (
        not isinstance(folder_id, str)
        or not folder_id.strip()
        or folder_id.strip().lower().startswith("replace")
    ):
        raise ValueError("'google_drive_folder_id' debe contener el ID de una carpeta de Drive.")
    folder_id = folder_id.strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]+", folder_id):
        raise ValueError("'google_drive_folder_id' tiene caracteres no válidos.")
    return folder_id


def _upload_files_to_drive(
    folder_id: str,
    files: list[Path],
    mimetype: str,
    description: str,
) -> list[str]:
    service, media_upload, http_error, auth_error = _drive_service()

    existing_by_name = {}
    page_token = None
    try:
        while True:
            response = service.files().list(
                q=f"'{folder_id}' in parents and trashed = false",
                spaces="drive",
                fields="nextPageToken, files(id, name)",
                pageSize=1000,
                pageToken=page_token,
            ).execute()
            for item in response.get("files", []):
                existing_by_name.setdefault(item["name"], []).append(item["id"])
            page_token = response.get("nextPageToken")
            if not page_token:
                break

        duplicates = [
            name for name in (path.name for path in files)
            if len(existing_by_name.get(name, [])) > 1
        ]
        if duplicates:
            raise WorkflowIntegrationError(
                "Hay archivos duplicados con el mismo nombre en la carpeta de Drive: "
                + ", ".join(sorted(set(duplicates)))
                + ". Resuelve los duplicados y vuelve a intentar."
            )

        uploaded = []
        for path in files:
            media = media_upload(str(path), mimetype=mimetype, resumable=True)
            matching_ids = existing_by_name.get(path.name, [])
            if matching_ids:
                service.files().update(
                    fileId=matching_ids[0],
                    media_body=media,
                    fields="id,name",
                ).execute()
            else:
                service.files().create(
                    body={"name": path.name, "parents": [folder_id]},
                    media_body=media,
                    fields="id,name",
                ).execute()
            uploaded.append(path.name)
    except (http_error, auth_error) as error:
        raise WorkflowIntegrationError(
            f"No se pudo copiar {description} a Google Drive: {error}"
        ) from error
    return uploaded


def upload_public_csvs(config: dict, unlinked: bool) -> list[str]:
    folder_id = _validated_drive_folder_id(config)
    _, files_by_table = public_csv_files(config, unlinked)
    files = [path for table, _ in TABLES for path in files_by_table[table]]
    return _upload_files_to_drive(folder_id, files, "text/csv", "los CSV públicos")


def upload_workbook_to_drive(config: dict) -> list[str]:
    folder_id = _validated_drive_folder_id(config)
    workbook = configured_public_directory(config) / OUTPUT_NAME
    if not workbook.is_file():
        raise FileNotFoundError(f"No existe el Excel unificado: {workbook}")
    return _upload_files_to_drive(
        folder_id,
        [workbook],
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "el Excel unificado",
    )


def deployment_package_path() -> Path:
    root = Path(__file__).resolve().parent
    return root / "distribucion_local" / DEPLOYMENT_PACKAGE_NAME


def create_deployment_package() -> Path:
    root = Path(__file__).resolve().parent
    output_path = deployment_package_path()
    output_path.parent.mkdir(parents=True, exist_ok=True)

    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f"{output_path.stem}.",
        suffix=".zip",
        dir=output_path.parent,
    )
    os.close(descriptor)
    temporary_path = Path(temporary_name)
    try:
        with zipfile.ZipFile(
            temporary_path,
            mode="w",
            compression=zipfile.ZIP_DEFLATED,
        ) as package:
            for relative_name in DEPLOYMENT_FILES:
                source_path = root / relative_name
                if not source_path.is_file():
                    raise FileNotFoundError(
                        f"Falta un archivo necesario para el paquete: {source_path}"
                    )
                archive_name = (
                    Path("censo_local")
                    .joinpath(*Path(relative_name).parts)
                    .as_posix()
                )
                package.write(source_path, arcname=archive_name)
        os.replace(temporary_path, output_path)
    finally:
        if temporary_path.exists():
            temporary_path.unlink()
    return output_path


def configured_public_directory(config: dict) -> Path:
    return _configured_path(config, "dir_zona2_anon", "zona_publica")
