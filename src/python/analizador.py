"""Revision completa de una o varias carpetas: FirmaEC + sellos en escaneos + reportes."""

from __future__ import annotations

import ctypes
import json
import os
import subprocess
import threading
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from clasificador_pdf import clasificar_tipo, tiene_campo_firmado
from detector_visual import EXTENSIONES_IMAGEN, DetectorSellos, normalizar_nombre
from validador_firmaec import MotorFirmaEC

VALIDO = "VÁLIDO"
NO_VALIDO = "NO VÁLIDO"
SELLO_COPIADO = "NO VÁLIDO (sello escaneado)"
REVISAR = "REVISAR"
SIN_FIRMA = "SIN FIRMA DIGITAL"
ERROR = "ERROR"
ESTADOS = (VALIDO, NO_VALIDO, SELLO_COPIADO, REVISAR, SIN_FIRMA, ERROR)

EXTENSIONES_FIRMABLES = {".pdf", ".xml"}
EXTENSIONES = EXTENSIONES_FIRMABLES | EXTENSIONES_IMAGEN
IGNORAR = ("reporte_firmas_", "reporte_general_firmas", "resultados_firmas", "~$", "desktop.ini", "thumbs.db")

Progreso = Callable[[int, int, str], None]


class RevisionCancelada(Exception):
    pass


@dataclass
class Documento:
    ruta: Path
    raiz: Path
    estado: str = ""
    tipo: str = "Sin clasificar"
    observacion: str = ""
    firmaec: dict[str, Any] = field(default_factory=dict)
    sellos: list[dict[str, Any]] = field(default_factory=list)
    error_visual: str = ""
    campo_firmado: bool = False

    @property
    def nombre(self) -> str:
        return self.ruta.name

    @property
    def carpeta(self) -> str:
        """Carpeta relativa a la seleccionada (incluyendo su nombre)."""
        return str(self.ruta.parent.relative_to(self.raiz.parent))

    @property
    def firmas(self) -> list[dict[str, Any]]:
        return self.firmaec.get("firmas") or []

    def revocacion(self, firma: dict[str, Any]) -> str:
        return (self.firmaec.get("revocacion") or {}).get(firma.get("serial"), [""])[0]

    def firma_valida(self, firma: dict[str, Any]) -> bool:
        """Mismo criterio que la libreria de FirmaEC."""
        return bool(
            firma.get("integridad_firma")
            and firma.get("vigente_al_firmar")
            and firma.get("certificado_reconocido")
            and not (firma.get("fecha_revocacion") and firma["fecha_revocacion"] <= (firma.get("fecha_firma") or ""))
        )

    def to_dict(self) -> dict[str, Any]:
        datos = asdict(self)
        datos["ruta"], datos["raiz"] = str(self.ruta), str(self.raiz)
        return datos


@dataclass
class Resultado:
    raices: list[Path]
    documentos: list[Documento]
    no_revisados: list[Path]
    generado_en: datetime
    reporte_general: Path | None = None
    reportes_carpeta: list[Path] = field(default_factory=list)
    avisos: list[str] = field(default_factory=list)

    def resumen(self) -> dict[str, int]:
        conteo = {estado: 0 for estado in ESTADOS}
        for doc in self.documentos:
            conteo[doc.estado] += 1
        return conteo


def descubrir(raices: list[Path]) -> tuple[list[Documento], list[Path]]:
    vistos: set[Path] = set()
    documentos: list[Documento] = []
    otros: list[Path] = []
    for raiz in raices:
        for ruta in sorted(raiz.rglob("*"), key=lambda p: str(p).lower()):
            if ruta in vistos or not ruta.is_file() or ruta.name.lower().startswith(IGNORAR):
                continue
            vistos.add(ruta)
            if ruta.suffix.lower() in EXTENSIONES:
                documentos.append(Documento(ruta, raiz))
            else:
                otros.append(ruta)
    return documentos, otros


def _bajar_prioridad() -> None:
    """Prioridad "por debajo de lo normal"; la heredan los procesos de Tesseract."""
    if os.name == "nt":
        kernel = ctypes.windll.kernel32
        kernel.GetCurrentProcess.restype = ctypes.c_void_p
        kernel.SetPriorityClass.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        kernel.SetPriorityClass(kernel.GetCurrentProcess(), subprocess.BELOW_NORMAL_PRIORITY_CLASS)


def _inspeccionar(ruta: str, firmado: bool, buscar_sellos: bool, usar_ocr: bool):
    """Se ejecuta en procesos separados (pdfium y OCR)."""
    camino = Path(ruta)
    tipo = clasificar_tipo(camino)
    campo = not firmado and tiene_campo_firmado(camino)
    if not buscar_sellos or camino.suffix.lower() == ".xml":
        return tipo, [], "", campo
    try:
        sellos = DetectorSellos(usar_ocr=usar_ocr and not firmado).analizar(camino, firmado=firmado)
        return tipo, [s.to_dict() for s in sellos], "", campo
    except Exception as exc:
        return tipo, [], f"{type(exc).__name__}: {exc}", campo


def _sellos_sin_firmante(doc: Documento) -> list[str]:
    """Sellos QR dentro de un documento firmado cuyo nombre no coincide con ningun firmante."""
    firmantes = [normalizar_nombre(f.get("nombre") or "") for f in doc.firmas]
    ajenos = []
    for sello in doc.sellos:
        nombre = normalizar_nombre(sello.get("firmante") or "")
        if sello["metodo"] == "QR" and nombre:
            if not any(len(nombre & f) >= min(3, len(nombre), len(f) or 99) for f in firmantes):
                ajenos.append(sello["firmante"])
    return sorted(set(ajenos))


def evaluar(doc: Documento) -> None:
    datos = doc.firmaec
    if datos.get("error"):
        doc.estado, doc.observacion = ERROR, datos["error"]
        return

    notas: list[str] = []
    if doc.firmas:
        invalido = not datos.get("firmas_validas") or datos.get("documento_integro") is False
        if datos.get("mensaje"):
            notas.append(datos["mensaje"])
        if datos.get("documento_integro") is False:
            notas.append("El documento fue modificado después de firmar (las firmas no cubren todo)")
        for f in doc.firmas:
            quien = f.get("nombre") or "Firmante"
            if f.get("integridad_firma") is False:
                notas.append(f"Firma de {quien} alterada o corrupta")
            if f.get("vigente_al_firmar") is False:
                notas.append(f"Certificado de {quien} no estaba vigente al firmar")
            if f.get("certificado_reconocido") is False:
                notas.append(f"Certificado de {quien} no reconocido por FirmaEC")
            if f.get("fecha_revocacion"):
                notas.append(f"Certificado de {quien} revocado el {f['fecha_revocacion']}")

        dudas = []
        if any(doc.revocacion(f) == "NO_VERIFICADA" for f in doc.firmas):
            dudas.append("No se pudo verificar la revocación (sin conexión con la entidad). Volver a revisar")
        if datos.get("alerta_seguridad"):
            dudas.append(f"Alerta de FirmaEC: {datos['alerta_seguridad']}")
        ajenos = _sellos_sin_firmante(doc)
        if ajenos:
            dudas.append("Tiene sello dibujado sin firma digital de: " + ", ".join(ajenos))
        doc.estado = NO_VALIDO if invalido else REVISAR if dudas else VALIDO
        doc.observacion = ". ".join(notas + dudas)
        return

    if datos.get("firma_ilegible"):
        doc.estado, doc.observacion = NO_VALIDO, datos["mensaje"]
        return

    if doc.campo_firmado:
        doc.estado = NO_VALIDO
        doc.observacion = (
            "El PDF trae un campo de firma digital que FirmaEC no reconoce (archivo dañado o re-guardado "
            "con otro programa). Pedir el original firmado"
        )
        return

    seguros = [s for s in doc.sellos if s["metodo"] in ("QR", "TEXTO")]
    if seguros:
        nombres = sorted({s["firmante"] for s in seguros if s["firmante"]})
        paginas = sorted({s["pagina"] for s in seguros})
        doc.estado = SELLO_COPIADO
        doc.observacion = (
            "Se ve un sello de firma electrónica pero el archivo NO está firmado digitalmente "
            f"(pág. {', '.join(map(str, paginas))})"
            + (f". Nombre en el sello: {', '.join(nombres)}" if nombres else "")
            + ". Pedir el original firmado"
        )
    elif doc.sellos:
        paginas = sorted({s["pagina"] for s in doc.sellos})
        doc.estado = REVISAR
        doc.observacion = (
            "Sin firma digital. Hay un QR ilegible que puede ser un sello de firma copiado "
            f"(pág. {', '.join(map(str, paginas))}). Revisar a simple vista"
        )
    elif doc.error_visual:
        doc.estado = REVISAR
        doc.observacion = f"Sin firma digital y no se pudo inspeccionar la imagen ({doc.error_visual})"
    else:
        doc.estado = SIN_FIRMA
        doc.observacion = "Sin firma digital"


def revisar(
    carpetas: list[str | Path],
    carpeta_salida: str | Path | None = None,
    buscar_sellos: bool = True,
    usar_ocr: bool = True,
    reporte_por_carpeta: bool = True,
    progreso: Progreso | None = None,
    cancelar: threading.Event | None = None,
) -> Resultado:
    from reportes import generar_reportes

    raices = [Path(c).resolve() for c in carpetas]
    if not raices:
        raise ValueError("No se seleccionó ninguna carpeta")
    for raiz in raices:
        if not raiz.is_dir():
            raise FileNotFoundError(f"Carpeta no encontrada: {raiz}")

    cancelar = cancelar or threading.Event()
    avisar = progreso or (lambda *_: None)
    avisar(0, 1, "Buscando documentos...")
    documentos, otros = descubrir(raices)
    total = len(documentos) * 2
    hechos = 0
    avisos: list[str] = []
    if buscar_sellos and usar_ocr and DetectorSellos().idioma_ocr is None:
        avisos.append("Tesseract OCR no está instalado: en los escaneos solo se buscaron códigos QR.")

    def comprobar() -> None:
        if cancelar.is_set():
            raise RevisionCancelada()

    # 1) FirmaEC (PDF y XML). Cada hilo mantiene su propio proceso Java.
    firmables = [d for d in documentos if d.ruta.suffix.lower() in EXTENSIONES_FIRMABLES]
    hechos += len(documentos) - len(firmables)
    if firmables:
        avisar(hechos, total, "Preparando FirmaEC...")
        MotorFirmaEC()  # compila una sola vez y falla pronto si FirmaEC no esta disponible
        local = threading.local()
        motores: list[MotorFirmaEC] = []

        def validar(doc: Documento) -> None:
            if cancelar.is_set():
                return
            if not hasattr(local, "motor"):
                local.motor = MotorFirmaEC()
                motores.append(local.motor)
            doc.firmaec = local.motor.validar(doc.ruta)

        try:
            with ThreadPoolExecutor(max_workers=3) as hilos:
                futuros = {hilos.submit(validar, d): d for d in firmables}
                for futuro in as_completed(futuros):
                    futuro.result()
                    hechos += 1
                    avisar(hechos, total, f"Validando firmas: {futuros[futuro].nombre}")
        finally:
            for motor in motores:
                motor.cerrar()
    comprobar()

    # 2) Tipo de documento y sellos dibujados, en paralelo.
    os.environ["OMP_THREAD_LIMIT"] = "1"
    # Se usa la mitad del equipo y con prioridad baja para poder seguir trabajando mientras revisa.
    trabajadores = max(1, min(4, (os.cpu_count() or 2) // 2))
    procesos = ProcessPoolExecutor(max_workers=trabajadores, initializer=_bajar_prioridad)
    try:
        futuros = {
            procesos.submit(_inspeccionar, str(d.ruta), bool(d.firmas), buscar_sellos, usar_ocr): d
            for d in documentos
            if not d.firmaec.get("error")
        }
        hechos += len(documentos) - len(futuros)
        for futuro in as_completed(futuros):
            comprobar()
            doc = futuros[futuro]
            try:
                doc.tipo, doc.sellos, doc.error_visual, doc.campo_firmado = futuro.result()
            except Exception as exc:
                doc.error_visual = f"{type(exc).__name__}: {exc}"
            hechos += 1
            avisar(hechos, total, f"Revisando escaneos: {doc.nombre}")
    finally:
        procesos.shutdown(cancel_futures=True)

    for doc in documentos:
        evaluar(doc)

    resultado = Resultado(raices, documentos, otros, datetime.now(), avisos=avisos)
    avisar(total, total, "Generando reportes...")
    salida = Path(carpeta_salida).resolve() if carpeta_salida else raices[0]
    generar_reportes(resultado, salida, reporte_por_carpeta)

    datos = {
        "generado_en": resultado.generado_en.isoformat(timespec="seconds"),
        "carpetas": [str(r) for r in raices],
        "resumen": resultado.resumen(),
        "documentos": [d.to_dict() for d in documentos],
    }
    (salida / "resultados_firmas.json").write_text(json.dumps(datos, indent=2, ensure_ascii=False), encoding="utf-8")
    return resultado
