"""Detecta sellos de firma electronica que estan "dibujados" en la pagina (escaneos y copias).

El sello de FirmaEC lleva un QR cuyo contenido es del tipo::

    FIRMADO POR: NOMBRE ... FECHA: ... VALIDAR CON: https://www.firmadigital.gob.ec

Orden de la evidencia, de mas a menos fuerte:

1. QR legible con ese contenido (prueba directa; ademas da el nombre y la fecha).
2. Texto del sello leido en la pagina ("Firmado electronicamente por", "Validar ... FirmaEC").
3. QR que se ve pero no se puede leer (copia borrosa): queda para revision manual.

Un QR con otro contenido, un codigo de barras o la palabra "firma" suelta NO cuentan.
"""

from __future__ import annotations

import math
import os
import re
import subprocess
import sys
import unicodedata
from dataclasses import asdict, dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import pypdfium2 as pdfium
import zxingcpp
from PIL import Image

try:
    import pytesseract
except ImportError:  # pragma: no cover - el OCR es opcional
    pytesseract = None


class _PopenSinVentana(subprocess.Popen):
    """Evita que Tesseract abra una ventana de consola en cada llamada.

    pytesseract no la oculta en todas sus funciones (get_languages, por ejemplo).
    """

    def __init__(self, *args, **kwargs):
        kwargs["creationflags"] = kwargs.get("creationflags", 0) | subprocess.CREATE_NO_WINDOW
        super().__init__(*args, **kwargs)


if os.name == "nt":
    subprocess.Popen = _PopenSinVentana

DPI = 250
MAX_PAGINAS = 40
EXTENSIONES_IMAGEN = {".jpg", ".jpeg", ".png"}

PATRON_SELLO = re.compile(
    r"firmad[oa]\s+(electr[oó0]nica|digital)mente"
    r"|validar\s+[uúü]nicamente"
    r"|con\s+firma\s?ec\b"
    r"|firmadigital\.gob",
    re.IGNORECASE,
)
# Mas tolerante a errores de OCR; solo se usa sobre el recorte pegado a un bloque tipo QR.
PATRON_SELLO_BORROSO = re.compile(
    r"irmado\s+\S*ectr|alidar\s+\S*camente|alidar\s+\S+\s+con\s+\S?irma|con\s+\S?irma\s?[E3]C",
    re.IGNORECASE,
)


@dataclass
class Sello:
    pagina: int
    metodo: str  # "QR" | "TEXTO" | "QR_ILEGIBLE"
    firmante: str = ""
    fecha: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def normalizar_nombre(nombre: str) -> set[str]:
    texto = unicodedata.normalize("NFD", nombre.upper())
    texto = "".join(c for c in texto if unicodedata.category(c) != "Mn")
    return set(re.findall(r"[A-Z]+", texto))


@lru_cache(maxsize=None)  # se consulta una sola vez por proceso
def configurar_tesseract() -> str | None:
    """Devuelve el idioma OCR disponible, o None si Tesseract no esta instalado."""
    if pytesseract is None:
        return None
    ruta = os.environ.get("TESSERACT_CMD") or r"C:\Program Files\Tesseract-OCR\tesseract.exe"
    incluido = Path(sys.executable).parent / "tesseract"
    if getattr(sys, "frozen", False) and (incluido / "tesseract.exe").exists():
        ruta = str(incluido / "tesseract.exe")
        os.environ["TESSDATA_PREFIX"] = str(incluido / "tessdata")
    if Path(ruta).exists():
        pytesseract.pytesseract.tesseract_cmd = ruta
    try:
        idiomas = pytesseract.get_languages(config="")
    except Exception:
        return None
    return "spa" if "spa" in idiomas else "eng"


class DetectorSellos:
    def __init__(self, usar_ocr: bool = True) -> None:
        self.idioma_ocr = configurar_tesseract() if usar_ocr else None

    # ---------------------------------------------------------------- paginas
    def _paginas(self, ruta: Path, con_formularios: bool):
        if ruta.suffix.lower() in EXTENSIONES_IMAGEN:
            yield 1, np.array(Image.open(ruta).convert("L")), ""
            return
        doc = pdfium.PdfDocument(str(ruta))
        try:
            if con_formularios:
                doc.init_forms()
            for i in range(min(len(doc), MAX_PAGINAS)):
                pagina = doc[i]
                ancho, alto = pagina.get_size()
                # Limita el tamaño para paginas escaneadas con dimensiones enormes.
                escala = min(DPI / 72, 4000 / max(ancho, alto, 1))
                imagen = pagina.render(scale=escala, grayscale=True).to_pil()
                texto = pagina.get_textpage().get_text_range()
                yield i + 1, np.array(imagen.convert("L")), texto
        finally:
            doc.close()

    # --------------------------------------------------------------------- QR
    @staticmethod
    def _sello_desde_qr(contenido: str, pagina: int) -> Sello | None:
        mayus = contenido.upper()
        if "FIRMADO POR" not in mayus and "FIRMADIGITAL.GOB" not in mayus and "FIRMAEC" not in mayus:
            return None
        nombre = re.search(r"FIRMADO POR:[ \t]*(.+)", contenido, re.IGNORECASE)
        fecha = re.search(r"FECHA:[ \t]*(\d{4}-\d{2}-\d{2})[T ]?(\d{2}:\d{2}:\d{2})?", contenido, re.IGNORECASE)
        return Sello(
            pagina,
            "QR",
            nombre.group(1).strip() if nombre else "",
            " ".join(x for x in fecha.groups() if x) if fecha else "",
        )

    @staticmethod
    def _buscar_cuadros_qr(gris: np.ndarray) -> list[tuple[int, int, int, int]]:
        """Localiza QR por sus tres cuadrados de esquina, aunque no se puedan decodificar."""
        _, binaria = cv2.threshold(gris, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
        contornos, jerarquia = cv2.findContours(binaria, cv2.RETR_TREE, cv2.CHAIN_APPROX_SIMPLE)
        if jerarquia is None:
            return []
        jerarquia = jerarquia[0]

        esquinas: list[tuple[float, float, float]] = []
        for i, contorno in enumerate(contornos):
            hijo = jerarquia[i][2]
            if hijo < 0 or jerarquia[hijo][2] < 0:
                continue
            x, y, w, h = cv2.boundingRect(contorno)
            if not (10 <= w <= 90 and 10 <= h <= 90 and 0.75 <= w / h <= 1.33):
                continue
            _, _, wn, hn = cv2.boundingRect(contornos[jerarquia[hijo][2]])
            if not 1.6 <= math.sqrt((w * h) / max(wn * hn, 1)) <= 3.6:
                continue
            esquinas.append((x + w / 2, y + h / 2, (w + h) / 2))

        cuadros: list[tuple[int, int, int, int]] = []
        if len(esquinas) > 60:  # tramas o fondos repetitivos
            return cuadros
        for a in esquinas:
            cercanas = [
                e for e in esquinas
                if e is not a and abs(e[2] - a[2]) <= 0.3 * a[2] and math.dist(a[:2], e[:2]) <= a[2] * 16
            ]
            for j, b in enumerate(cercanas):
                for c in cercanas[j + 1:]:
                    d1, d2, d3 = math.dist(a[:2], b[:2]), math.dist(a[:2], c[:2]), math.dist(b[:2], c[:2])
                    if min(d1, d2) < a[2] * 2.2 or abs(d1 - d2) > 0.12 * d1:
                        continue
                    if abs(d3 - d1 * math.sqrt(2)) > 0.12 * d3:
                        continue
                    xs, ys = (a[0], b[0], c[0]), (a[1], b[1], c[1])
                    m = a[2] / 2
                    caja = (int(min(xs) - m), int(min(ys) - m), int(max(xs) + m), int(max(ys) + m))
                    if not any(abs(caja[0] - k[0]) < 30 and abs(caja[1] - k[1]) < 30 for k in cuadros):
                        cuadros.append(caja)
        return cuadros

    @staticmethod
    def _buscar_bloques_densos(gris: np.ndarray) -> list[tuple[int, int, int, int]]:
        """Cuadrados con textura de QR, para copias donde ya no se distinguen las esquinas."""
        _, binaria = cv2.threshold(gris, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
        horizontal = (cv2.absdiff(binaria[:, 1:], binaria[:, :-1]) > 0).astype(np.float32)
        vertical = (cv2.absdiff(binaria[1:, :], binaria[:-1, :]) > 0).astype(np.float32)
        h = cv2.boxFilter(horizontal, -1, (31, 31))[:-1, :]
        v = cv2.boxFilter(vertical, -1, (31, 31))[:, :-1]
        mascara = ((h > 0.11) & (v > 0.11)).astype(np.uint8) * 255
        mascara = cv2.morphologyEx(mascara, cv2.MORPH_CLOSE, np.ones((7, 7), np.uint8))
        mascara = cv2.morphologyEx(mascara, cv2.MORPH_OPEN, np.ones((25, 25), np.uint8))
        bloques = []
        for c in cv2.findContours(mascara, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]:
            x, y, w, alto = cv2.boundingRect(c)
            if not (80 <= w <= 320 and 80 <= alto <= 320 and 0.8 <= w / alto <= 1.25):
                continue
            if cv2.contourArea(c) / (w * alto) <= 0.7:
                continue
            if 0.28 < binaria[y:y + alto, x:x + w].mean() / 255 < 0.7:
                bloques.append((x, y, x + w, y + alto))
        return bloques[:8]

    @staticmethod
    def _recorte(gris: np.ndarray, x0: int, y0: int, x1: int, y1: int) -> np.ndarray:
        return gris[max(0, y0):min(gris.shape[0], y1), max(0, x0):min(gris.shape[1], x1)]

    def _reintentar_qr(self, gris: np.ndarray, caja: tuple[int, int, int, int]) -> str | None:
        x0, y0, x1, y1 = caja
        m = (x1 - x0) // 6
        zona = self._recorte(gris, x0 - m, y0 - m, x1 + m, y1 + m)
        if zona.size == 0:
            return None
        for escala in (2, 3):
            ampliada = cv2.resize(zona, None, fx=escala, fy=escala, interpolation=cv2.INTER_CUBIC)
            nitida = cv2.addWeighted(ampliada, 1.8, cv2.GaussianBlur(ampliada, (0, 0), 3), -0.8, 0)
            for variante in (ampliada, nitida):
                for res in zxingcpp.read_barcodes(variante, formats=zxingcpp.BarcodeFormat.QRCode):
                    return res.text
        return None

    def _ocr(self, imagen: np.ndarray, psm: int) -> str:
        if self.idioma_ocr is None or imagen.size == 0:
            return ""
        try:
            return pytesseract.image_to_string(imagen, lang=self.idioma_ocr, config=f"--psm {psm}")
        except Exception:
            return ""

    def _texto_junto_a(self, gris: np.ndarray, caja: tuple[int, int, int, int]) -> str:
        """En el sello de FirmaEC el nombre y la leyenda estan a la derecha del QR."""
        x0, y0, x1, y1 = caja
        lado = x1 - x0
        zona = self._recorte(gris, x1, y0 - lado // 8, x1 + int(lado * 3.2), y1 + lado // 8)
        if zona.size == 0:
            return ""
        return self._ocr(cv2.resize(zona, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC), 6)

    @staticmethod
    def _es_texto_de_sello(texto: str) -> bool:
        return bool(PATRON_SELLO.search(texto) or PATRON_SELLO_BORROSO.search(texto))

    @staticmethod
    def _nombre_en(texto: str) -> str:
        """Lineas en mayusculas (nombre del firmante en el sello)."""
        lineas = (linea.strip(" :|.!'") for linea in texto.splitlines())
        return " ".join(l for l in lineas if re.fullmatch(r"[A-ZÁÉÍÓÚÑ]{3,}( [A-ZÁÉÍÓÚÑ]{2,})*", l))

    # ----------------------------------------------------------------- pagina
    def _analizar_pagina(self, num: int, gris: np.ndarray, texto_pdf: str, solo_qr: bool) -> list[Sello]:
        sellos: list[Sello] = []
        leidos: list[tuple[float, float]] = []

        for res in zxingcpp.read_barcodes(gris, formats=zxingcpp.BarcodeFormat.QRCode):
            p = res.position
            leidos.append(((p.top_left.x + p.bottom_right.x) / 2, (p.top_left.y + p.bottom_right.y) / 2))
            sello = self._sello_desde_qr(res.text, num)
            if sello:
                sellos.append(sello)

        ilegibles: list[tuple[int, int, int, int]] = []
        for caja in self._buscar_cuadros_qr(gris):
            if any(caja[0] <= x <= caja[2] and caja[1] <= y <= caja[3] for x, y in leidos):
                continue
            contenido = self._reintentar_qr(gris, caja)
            if contenido is None:
                ilegibles.append(caja)
            else:
                sello = self._sello_desde_qr(contenido, num)
                if sello:
                    sellos.append(sello)

        if solo_qr:
            return sellos

        for caja in ilegibles:
            texto = self._texto_junto_a(gris, caja)
            metodo = "TEXTO" if self._es_texto_de_sello(texto) else "QR_ILEGIBLE"
            sellos.append(Sello(num, metodo, self._nombre_en(texto)))

        if not sellos:
            for caja in self._buscar_bloques_densos(gris):
                if any(caja[0] <= x <= caja[2] and caja[1] <= y <= caja[3] for x, y in leidos):
                    continue
                contenido = self._reintentar_qr(gris, caja)
                if contenido is not None:
                    sello = self._sello_desde_qr(contenido, num)
                    if sello:
                        sellos.append(sello)
                    continue
                texto = self._texto_junto_a(gris, caja)
                nombre = self._nombre_en(texto)
                if self._es_texto_de_sello(texto):
                    sellos.append(Sello(num, "TEXTO", nombre))
                elif len(nombre.split()) >= 3:
                    sellos.append(Sello(num, "QR_ILEGIBLE", nombre))

        if not any(s.metodo in ("QR", "TEXTO") for s in sellos):
            texto = texto_pdf if PATRON_SELLO.search(texto_pdf or "") else ""
            if not texto:
                texto = self._ocr(gris, 3)
            if PATRON_SELLO.search(texto):
                sellos.append(Sello(num, "TEXTO"))
        return sellos

    # ------------------------------------------------------------------ API
    def analizar(self, ruta: Path, firmado: bool = False) -> list[Sello]:
        """Sellos dibujados en el documento.

        En documentos con firma digital solo se leen los QR del contenido de la pagina (sin los
        campos de firma), para detectar sellos copiados de personas que no firmaron realmente.
        """
        sellos: list[Sello] = []
        for num, gris, texto in self._paginas(ruta, con_formularios=not firmado):
            sellos.extend(self._analizar_pagina(num, gris, texto, solo_qr=firmado))
        return sellos
