"""Clasifica el tipo documental, primero por el nombre del archivo y luego por su texto."""

from __future__ import annotations

import logging
import re
from pathlib import Path

try:
    from pypdf import PdfReader
except ImportError:  # pragma: no cover
    PdfReader = None  # type: ignore[assignment]

logging.getLogger("pypdf").setLevel(logging.CRITICAL)

# El orden importa: un oficio o una factura suelen mencionar "CUR" dentro de su texto.
REGLAS_NOMBRE: list[tuple[str, str]] = [
    ("Oficio / Circular", r"oficio|circular|memorando"),
    ("Factura", r"factura|\bfc\b"),
    ("Orden de trabajo", r"\bo\.?\s?t\.?\b|orden de trabajo|\blemm\b"),
    ("Orden de cobro / Arancel", r"orden\s*(de\s*)?cobro|ordencobro|arancel"),
    ("Comprobante de pago", r"comprobante de pago|transferencia|\bc\.\s?p\b|\bc\.\s?d\b"),
    ("Reporte / CUR", r"reportecomprobante|\bcur\b|\brep\b|reporte"),
    ("Informe", r"informe|\bacta\b|certificado"),
]

REGLAS_TEXTO: list[tuple[str, str]] = [
    ("Oficio / Circular", r"\boficio\s+(n[°ºo]\.?|nro\.?)|\bcircular\b|\bmemorando\b"),
    ("Factura", r"\bfactura\b|nota de venta"),
    ("Orden de trabajo", r"orden de trabajo"),
    ("Orden de cobro / Arancel", r"orden de cobro|\barancel\b"),
    ("Comprobante de pago", r"transferencia exitosa|\brecibo\b|comprobante de (pago|ingreso)"),
    ("Reporte / CUR", r"comprobante\s+[uú]nico\s+de\s+registro|\bcur\b"),
    ("Informe", r"\binforme\b|acta de entrega|\bcertificado\b"),
]


def extraer_texto(ruta: Path, max_paginas: int = 3) -> str:
    if PdfReader is None or ruta.suffix.lower() != ".pdf":
        return ""
    try:
        return "\n".join((p.extract_text() or "") for p in PdfReader(str(ruta)).pages[:max_paginas])
    except Exception:
        return ""


def tiene_campo_firmado(ruta: Path) -> bool:
    """True si el PDF contiene un campo de firma digital lleno (aunque FirmaEC no lo lea)."""
    if PdfReader is None or ruta.suffix.lower() != ".pdf":
        return False
    try:
        campos = PdfReader(str(ruta)).get_fields() or {}
        return any(c.get("/FT") == "/Sig" and c.get("/V") for c in campos.values())
    except Exception:
        return False


def clasificar_tipo(ruta: Path) -> str:
    nombre = ruta.stem.lower().replace("_", " ").replace("-", " ")
    for categoria, patron in REGLAS_NOMBRE:
        if re.search(patron, nombre):
            return categoria
    if ruta.suffix.lower() == ".xml":
        return "XML Electrónico"
    texto = extraer_texto(ruta).lower()
    for categoria, patron in REGLAS_TEXTO:
        if re.search(patron, texto):
            return categoria
    return "Sin clasificar"
