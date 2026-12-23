"""Genera los Excel de evidencia: uno por carpeta y uno general."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Iterable

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

from analizador import ERROR, ESTADOS, NO_VALIDO, REVISAR, SELLO_COPIADO, SIN_FIRMA, VALIDO, Documento, Resultado

COLORES = {
    VALIDO: "D1FAE5",
    NO_VALIDO: "FECACA",
    SELLO_COPIADO: "FCA5A5",
    REVISAR: "FEF3C7",
    SIN_FIRMA: "E5E7EB",
    ERROR: "FBCFE8",
}
RELLENO_CABECERA = PatternFill("solid", fgColor="9BA3D6")
RELLENO_FIRMA = PatternFill("solid", fgColor="E9ECF8")
BORDE = Border(*(Side(style="thin", color="C7CBE0"),) * 4)
NEGRITA = Font(bold=True, size=10)
NORMAL = Font(size=10)
ENLACE = Font(size=10, color="1D4ED8", underline="single")

COLUMNAS_FIRMA = [
    ("Cédula de Identidad", 16),
    ("Nombres y Apellidos", 34),
    ("Cargo", 22),
    ("Institución / Razón social", 26),
    ("Razón / Localización", 22),
    ("Fecha de Firmado", 19),
    ("Entidad Certificadora", 24),
    ("Fecha de Emisión", 19),
    ("Fecha de Expiración", 19),
    ("Fecha de Revocación", 24),
    ("Sellado de Tiempo", 19),
    ("Integridad", 12),
    ("Válido", 8),
]


def _escribir(ws: Worksheet, fila: int, col: int, valor: Any, fuente: Font = NORMAL, relleno: str | PatternFill | None = None):
    if isinstance(valor, str):
        valor = ILLEGAL_CHARACTERS_RE.sub("", valor)
    celda = ws.cell(row=fila, column=col, value=valor)
    if isinstance(valor, str):
        celda.data_type = "s"  # un nombre que empiece con "=" no debe ejecutarse como formula
    celda.font = fuente
    celda.alignment = Alignment(vertical="top", wrap_text=True)
    if relleno:
        celda.fill = relleno if isinstance(relleno, PatternFill) else PatternFill("solid", fgColor=relleno)
    return celda


def _enlazar(celda, destino: Path, desde: Path) -> None:
    try:
        ruta = destino.relative_to(desde).as_posix()
    except ValueError:
        ruta = destino.as_uri()
    if "#" not in ruta:  # Excel interpreta "#" como ancla dentro del archivo
        celda.hyperlink = ruta
        celda.font = ENLACE


def _tabla(ws: Worksheet, columnas: list[tuple[str, int]], filas: Iterable[tuple[Documento | None, list[Any]]],
           base: Path, vacio: str) -> None:
    """Tabla simple. La columna "Estado" se colorea y la columna "Archivo" enlaza al documento."""
    for i, (titulo, ancho) in enumerate(columnas, start=1):
        celda = _escribir(ws, 1, i, titulo, NEGRITA, RELLENO_CABECERA)
        celda.border = BORDE
        ws.column_dimensions[get_column_letter(i)].width = ancho
    fila = 1
    for doc, valores in filas:
        fila += 1
        for i, valor in enumerate(valores, start=1):
            titulo = columnas[i - 1][0]
            relleno = COLORES.get(valor) if titulo == "Estado" else None
            celda = _escribir(ws, fila, i, valor, NORMAL, relleno)
            celda.border = BORDE
            if doc is not None and titulo == "Archivo":
                _enlazar(celda, doc.ruta, base)
    if fila == 1:
        _escribir(ws, 2, 1, vacio)
    else:
        ws.auto_filter.ref = f"A1:{get_column_letter(len(columnas))}{fila}"
    ws.freeze_panes = "A2"


def _detalle(ws: Worksheet, documentos: list[Documento], base: Path) -> None:
    """Un bloque por documento con toda la informacion que entrega FirmaEC de cada firma."""
    for i, (_, ancho) in enumerate(COLUMNAS_FIRMA, start=1):
        ws.column_dimensions[get_column_letter(i)].width = ancho
    fila = 1
    for doc in documentos:
        _escribir(ws, fila, 1, "Documento:", NEGRITA)
        ws.merge_cells(start_row=fila, start_column=2, end_row=fila, end_column=6)
        _enlazar(_escribir(ws, fila, 2, doc.nombre, NEGRITA), doc.ruta, base)
        _escribir(ws, fila, 7, "Estado:", NEGRITA)
        _escribir(ws, fila, 8, doc.estado, NEGRITA, COLORES[doc.estado])
        fila += 1
        _escribir(ws, fila, 1, "Total de firmantes:", NEGRITA)
        _escribir(ws, fila, 2, len(doc.firmas), NEGRITA).alignment = Alignment(horizontal="left", vertical="top")
        _escribir(ws, fila, 7, "Tipo de documento:", NEGRITA)
        _escribir(ws, fila, 8, doc.tipo)
        fila += 1
        if doc.observacion:
            _escribir(ws, fila, 1, "Observación:", NEGRITA)
            ws.merge_cells(start_row=fila, start_column=2, end_row=fila, end_column=len(COLUMNAS_FIRMA))
            _escribir(ws, fila, 2, doc.observacion)
            ws.row_dimensions[fila].height = 28
            fila += 1
        if doc.firmas:
            for i, (titulo, _) in enumerate(COLUMNAS_FIRMA, start=1):
                _escribir(ws, fila, i, titulo, NEGRITA, RELLENO_CABECERA).border = BORDE
            fila += 1
            for f in doc.firmas:
                for i, valor in enumerate(_valores_firma(doc, f), start=1):
                    _escribir(ws, fila, i, valor, NORMAL, RELLENO_FIRMA).border = BORDE
                fila += 1
        fila += 1
    if not documentos:
        _escribir(ws, 1, 1, "No hay documentos firmados ni con sellos de firma en esta carpeta.")


def _valores_firma(doc: Documento, f: dict[str, Any]) -> list[Any]:
    if f.get("fecha_revocacion"):
        revocacion = f["fecha_revocacion"]
    elif doc.revocacion(f) == "NO_REVOCADO":
        revocacion = "No revocado"
    else:
        revocacion = "No se pudo verificar"
    institucion = " / ".join(x for x in (f.get("institucion"), f.get("razon_social"), f.get("ruc")) if x)
    razon = " / ".join(x for x in (f.get("razon"), f.get("localizacion")) if x)
    sello = f.get("sello_tiempo")
    if sello and f.get("sello_tiempo_emisor"):
        sello = f"{sello} ({f['sello_tiempo_emisor']})"
    integridad = {True: "Correcta", False: "ALTERADA", None: "No verificada"}[f.get("integridad_firma")]
    return [
        f.get("cedula") or "",
        f.get("nombre") or "",
        f.get("cargo") or "",
        institucion,
        razon,
        f.get("fecha_firma") or "",
        f.get("entidad_certificadora") or "",
        f.get("valido_desde") or "",
        f.get("valido_hasta") or "",
        revocacion,
        sello or "No",
        integridad,
        "✓" if doc.firma_valida(f) else "✗",
    ]


def _firmantes(doc: Documento) -> str:
    return " | ".join(f.get("nombre") or "" for f in doc.firmas)


def _guardar(wb: Workbook, destino: Path) -> Path:
    """Si el Excel anterior esta abierto, guarda con otro nombre en lugar de fallar."""
    for n in range(1, 20):
        ruta = destino if n == 1 else destino.with_name(f"{destino.stem} ({n}){destino.suffix}")
        try:
            wb.save(ruta)
            return ruta
        except PermissionError:
            continue
    raise PermissionError(f"No se pudo guardar {destino}. Cierre el archivo en Excel.")


def _reporte_carpeta(carpeta: Path, documentos: list[Documento], generado: str) -> Path:
    wb = Workbook()
    ws = wb.active
    ws.title = "Documentos"
    _tabla(
        ws,
        [("Archivo", 55), ("Estado", 28), ("Tipo Documento", 24), ("Total Firmas", 13), ("Firmas Válidas", 14),
         ("Firmantes", 45), ("Observación", 70), ("Fecha de revisión", 18)],
        (
            (d, [d.nombre, d.estado, d.tipo, len(d.firmas), sum(d.firma_valida(f) for f in d.firmas),
                 _firmantes(d), d.observacion, generado])
            for d in documentos
        ),
        carpeta,
        "Sin documentos",
    )
    _detalle(wb.create_sheet("Detalle de Firmas"), [d for d in documentos if d.firmas or d.sellos], carpeta)
    return _guardar(wb, carpeta / f"Reporte_Firmas_{carpeta.name}.xlsx")


def _reporte_general(resultado: Resultado, salida: Path, generado: str) -> Path:
    docs = resultado.documentos
    wb = Workbook()

    ws = wb.active
    ws.title = "Resumen"
    ws.column_dimensions["A"].width = 60
    for i in range(2, len(ESTADOS) + 3):
        ws.column_dimensions[get_column_letter(i)].width = 18
    _escribir(ws, 1, 1, "Revisión de firmas electrónicas", Font(bold=True, size=14))
    _escribir(ws, 2, 1, f"Generado: {generado}")
    fila = 3
    for aviso in resultado.avisos:
        fila += 1
        _escribir(ws, fila, 1, aviso, NEGRITA, COLORES[REVISAR])
    fila += 2
    for i, titulo in enumerate(("Carpeta", "Total", *ESTADOS), start=1):
        _escribir(ws, fila, i, titulo, NEGRITA, RELLENO_CABECERA).border = BORDE
    carpetas: dict[str, list[Documento]] = {}
    for d in docs:
        carpetas.setdefault(d.carpeta, []).append(d)
    for nombre, grupo in [*carpetas.items(), ("TOTAL", docs)]:
        fila += 1
        fuente = NEGRITA if nombre == "TOTAL" else NORMAL
        valores = [nombre, len(grupo), *(sum(d.estado == e for d in grupo) for e in ESTADOS)]
        for i, valor in enumerate(valores, start=1):
            relleno = COLORES[ESTADOS[i - 3]] if i >= 3 and valor else None
            _escribir(ws, fila, i, valor, fuente, relleno).border = BORDE

    def hoja(titulo, columnas, seleccion, valores, vacio):
        _tabla(wb.create_sheet(titulo), columnas, ((d, valores(d)) for d in seleccion), salida, vacio)

    def sellos(d: Documento, clave: str) -> str:
        return ", ".join(sorted({str(s[clave]) for s in d.sellos if s[clave]}))

    hoja(
        "Escaneos Firma Director",
        [("Archivo", 50), ("Estado", 28), ("Tipo Documento", 22), ("Evidencia Visual", 18),
         ("Nombre en el sello", 34), ("Fecha en el sello", 19), ("Página", 8),
         ("De Dónde Viene (Origen)", 40), ("Observación para Dirección", 70)],
        [d for d in docs if d.estado in (SELLO_COPIADO, REVISAR) and d.sellos and not d.firmas],
        lambda d: [d.nombre, d.estado, d.tipo, sellos(d, "metodo"), sellos(d, "firmante"), sellos(d, "fecha"),
                   sellos(d, "pagina"), d.carpeta, d.observacion],
        "No se encontraron documentos con sello de firma sin firma digital.",
    )
    comunes = [("Archivo", 50), ("Estado", 28), ("Tipo Documento", 22), ("De Dónde Viene (Origen)", 40)]
    hoja(
        "No Válidos y Por Revisar",
        comunes + [("Firmantes", 45), ("Observación", 80)],
        [d for d in docs if d.estado in (NO_VALIDO, SELLO_COPIADO, REVISAR, ERROR)],
        lambda d: [d.nombre, d.estado, d.tipo, d.carpeta, _firmantes(d), d.observacion],
        "Todos los documentos revisados están correctos.",
    )
    hoja(
        "Firmados Válidos",
        comunes + [("Total Firmas", 13), ("Firmantes", 70)],
        [d for d in docs if d.estado == VALIDO],
        lambda d: [d.nombre, d.estado, d.tipo, d.carpeta, len(d.firmas), _firmantes(d)],
        "No hay documentos firmados válidos.",
    )
    hoja(
        "Sin Firma (Soportes)",
        comunes + [("Observación", 40)],
        [d for d in docs if d.estado == SIN_FIRMA],
        lambda d: [d.nombre, d.estado, d.tipo, d.carpeta, d.observacion],
        "No hay documentos sin firma.",
    )
    _detalle(wb.create_sheet("Detalle por Documento"), [d for d in docs if d.firmas or d.sellos], salida)

    if resultado.no_revisados:
        ws = wb.create_sheet("Archivos No Revisados")
        ws.column_dimensions["A"].width = 120
        _escribir(ws, 1, 1, "Formato sin firma verificable (revisar aparte)", NEGRITA, RELLENO_CABECERA)
        for i, ruta in enumerate(resultado.no_revisados, start=2):
            _enlazar(_escribir(ws, i, 1, str(ruta)), ruta, salida)

    marca = resultado.generado_en.strftime("%Y-%m-%d_%H%M")
    return _guardar(wb, salida / f"Reporte_General_Firmas_{marca}.xlsx")


def generar_reportes(resultado: Resultado, salida: Path, por_carpeta: bool = True) -> None:
    salida.mkdir(parents=True, exist_ok=True)
    generado = resultado.generado_en.strftime("%Y-%m-%d %H:%M")
    if por_carpeta:
        carpetas: dict[Path, list[Documento]] = {}
        for doc in resultado.documentos:
            carpetas.setdefault(doc.ruta.parent, []).append(doc)
        for carpeta, documentos in carpetas.items():
            try:
                resultado.reportes_carpeta.append(_reporte_carpeta(carpeta, documentos, generado))
            except OSError as exc:
                resultado.avisos.append(f"No se pudo crear el reporte en {carpeta}: {exc}")
    resultado.reporte_general = _reporte_general(resultado, salida, generado)
