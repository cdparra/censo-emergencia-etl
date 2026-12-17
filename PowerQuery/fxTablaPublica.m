(NombreTabla as text) as table =>
let
    Configuracion = ConfiguracionFuentes,
    Fuente = Configuracion[Fuente],
    ArchivosOrigen =
        if Fuente = "Google Drive" then
            let
                Archivos = Record.Field(
                    Configuracion[GoogleDrive][Archivos],
                    NombreTabla
                ),
                Filas = List.Transform(
                    Archivos,
                    (Archivo as record) =>
                        [
                            Name = Archivo[Nombre],
                            Extension = ".csv",
                            Content =
                                let
                                    IdArchivo = Archivo[Id],
                                    ClaveRecurso = Archivo[ResourceKey],
                                    Parametros =
                                        if ClaveRecurso = null or ClaveRecurso = "" then
                                            [export = "download", id = IdArchivo]
                                        else
                                            [
                                                export = "download",
                                                id = IdArchivo,
                                                resourcekey = ClaveRecurso
                                            ]
                                in
                                    Web.Contents(
                                        "https://drive.google.com",
                                        [
                                            RelativePath = "uc",
                                            Query = Parametros
                                        ]
                                    )
                        ]
                )
            in
                if List.IsEmpty(Filas) then
                    #table({"Name", "Extension", "Content"}, {})
                else
                    Table.FromRecords(Filas)
        else if Fuente = "SharePoint" then
            let
                Origen = SharePoint.Files(
                    Configuracion[SharePoint][UrlSitio],
                    [ApiVersion = 15]
                ),
                RutaConfigurada = Text.Lower(
                    Text.TrimEnd(Configuracion[SharePoint][RutaCarpeta], "/")
                ),
                EnCarpeta = Table.SelectRows(
                    Origen,
                    each
                        Text.Lower(Text.TrimEnd([#"Folder Path"], "/"))
                            = RutaConfigurada
                )
            in
                Table.SelectColumns(EnCarpeta, {"Name", "Extension", "Content"})
        else if Fuente = "Local" then
            let
                Origen = Folder.Contents(Configuracion[Local][RutaCarpeta])
            in
                Table.SelectColumns(Origen, {"Name", "Extension", "Content"})
        else
            error Error.Record(
                "FuenteNoValida",
                "Fuente debe ser Google Drive, SharePoint o Local.",
                [Fuente = Fuente]
            ),
    ArchivosCSV = Table.SelectRows(
        ArchivosOrigen,
        each Text.Lower([Extension]) = ".csv"
    ),
    NombreBase = Text.Lower(NombreTabla),
    ArchivoConsolidado = Table.SelectRows(
        ArchivosCSV,
        each Text.Lower([Name]) = NombreBase & ".csv"
    ),
    ArchivosPorPartes = Table.SelectRows(
        ArchivosCSV,
        each Text.StartsWith(
            Text.Lower([Name]),
            NombreBase & "_",
            Comparer.Ordinal
        )
    ),
    ArchivosSeleccionados =
        if Table.RowCount(ArchivoConsolidado) > 0 then
            ArchivoConsolidado
        else
            ArchivosPorPartes,
    ArchivosOrdenados = Table.Sort(ArchivosSeleccionados, {{"Name", Order.Ascending}}),
    Tablas = List.Transform(
        ArchivosOrdenados[Content],
        each
            let
                Contenido = _,
                Texto = Text.FromBinary(Contenido, 65001),
                TextoSinBOM =
                    if Text.StartsWith(Texto, Character.FromNumber(65279)) then
                        Text.Range(Texto, 1)
                    else
                        Texto,
                TextoLimpio = Text.TrimStart(TextoSinBOM),
                EsPaginaHTML =
                    Text.StartsWith(Text.Lower(TextoLimpio), "<!doctype html")
                        or Text.StartsWith(Text.Lower(TextoLimpio), "<html"),
                TextoCSV =
                    if Fuente = "Google Drive" and EsPaginaHTML then
                        error Error.Record(
                            "DescargaNoCSV",
                            "Google Drive no devolvió un CSV. Compruebe el ID y el acceso con enlace.",
                            [Tabla = NombreTabla]
                        )
                    else
                        TextoSinBOM,
                DatosCSV = Csv.Document(
                    TextoCSV,
                    [
                        Delimiter = ",",
                        QuoteStyle = QuoteStyle.Csv
                    ]
                )
            in
                Table.PromoteHeaders(DatosCSV, [PromoteAllScalars = true])
    ),
    Resultado =
        if Table.IsEmpty(ArchivosSeleccionados) then
            error Error.Record(
                "ArchivosNoEncontrados",
                "No se encontraron archivos CSV para la tabla y la fuente seleccionadas.",
                [Tabla = NombreTabla, Fuente = Fuente]
            )
        else
            let
                EncabezadoEsperado = Table.ColumnNames(Tablas{0}),
                EncabezadosCoinciden = List.AllTrue(
                    List.Transform(
                        Tablas,
                        each Table.ColumnNames(_) = EncabezadoEsperado
                    )
                )
            in
                if EncabezadosCoinciden then
                    Table.Combine(Tablas)
                else
                    error Error.Record(
                        "EsquemaInconsistente",
                        "Los CSV de la misma tabla tienen encabezados diferentes.",
                        [Tabla = NombreTabla]
                    )
in
    Resultado
