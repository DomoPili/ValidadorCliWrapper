"""Acceso a la libreria de FirmaEC a traves del puente Java (ValidadorCliWrapper)."""

from __future__ import annotations

import argparse
import json
import os
import queue
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

EMPAQUETADO = getattr(sys, "frozen", False)  # True dentro de RevisionFirmas.exe
PROJECT_ROOT = Path(sys.executable).parent if EMPAQUETADO else Path(__file__).resolve().parents[2]
JAVA_SOURCE = PROJECT_ROOT / "src" / "java" / "main" / "ValidadorCliWrapper.java"
BUILD_DIR = PROJECT_ROOT / "build"
_CARPETA_FIRMAEC = Path(r"C:\Program Files\FirmaEC")
if EMPAQUETADO and (PROJECT_ROOT / "firmaec").is_dir():
    _CARPETA_FIRMAEC = PROJECT_ROOT / "firmaec"  # copia incluida en el paquete
FIRMAEC_JAR = Path(os.environ.get("FIRMAEC_JAR", _CARPETA_FIRMAEC / "cliente-jar-with-dependencies.jar"))
SIN_VENTANA = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _buscar_jdk() -> Path:
    """Carpeta bin de un JDK 17 o superior (se necesita javac)."""
    candidatos = []
    if os.environ.get("JAVA_HOME"):
        candidatos.append(Path(os.environ["JAVA_HOME"]) / "bin")
    for base in (Path(r"C:\Program Files\Java"), Path(r"C:\Program Files\Eclipse Adoptium")):
        candidatos.extend(sorted((p / "bin" for p in base.glob("*jdk*")), reverse=True))
    for carpeta in candidatos:
        if (carpeta / "javac.exe").exists():
            return carpeta
    raise FileNotFoundError("No se encontro un JDK (javac). Instale Java JDK 17 o configure JAVA_HOME.")


def compilar_wrapper() -> Path:
    """Devuelve el java.exe a usar, compilando antes el puente Java si hace falta.

    El ejecutable trae el puente ya compilado, su copia de FirmaEC y el Java de FirmaEC.
    """
    if not FIRMAEC_JAR.exists():
        raise FileNotFoundError(f"No se encontro FirmaEC. Falta el archivo: {FIRMAEC_JAR}")
    if EMPAQUETADO:
        java = FIRMAEC_JAR.parent / "jre" / "bin" / "java.exe"
        if not java.exists():
            raise FileNotFoundError(f"No se encontro el Java de FirmaEC: {java}. Vuelva a extraer el paquete completo.")
        return java
    jdk = _buscar_jdk()
    BUILD_DIR.mkdir(parents=True, exist_ok=True)

    jar, fuente = FIRMAEC_JAR.stat(), JAVA_SOURCE.stat()
    huella = f"{jar.st_size}:{jar.st_mtime_ns}:{fuente.st_size}:{fuente.st_mtime_ns}"
    marca = BUILD_DIR / "compilado.txt"
    if (BUILD_DIR / "ValidadorCliWrapper.class").exists() and marca.exists() and marca.read_text() == huella:
        return jdk / "java.exe"

    proc = subprocess.run(
        [str(jdk / "javac.exe"), "-encoding", "UTF-8", "-cp", str(FIRMAEC_JAR), "-d", str(BUILD_DIR), str(JAVA_SOURCE)],
        capture_output=True,
        text=True,
        errors="replace",
        creationflags=SIN_VENTANA,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            "No se pudo compilar el puente con FirmaEC. Es probable que una actualizacion de FirmaEC "
            f"haya cambiado su libreria.\n{proc.stderr.strip()}"
        )
    marca.write_text(huella)
    return jdk / "java.exe"


class MotorFirmaEC:
    """Un proceso Java que valida documentos uno tras otro (se reutiliza para ir mas rapido)."""

    def __init__(self, timeout: int = 180) -> None:
        self.timeout = timeout
        self.java = compilar_wrapper()
        self._proc: subprocess.Popen | None = None
        self._respuestas: queue.Queue = queue.Queue()

    def _iniciar(self) -> None:
        self._respuestas = queue.Queue()
        self._proc = subprocess.Popen(
            [
                str(self.java),
                "-Djava.awt.headless=true",
                "-cp",
                f"{BUILD_DIR}{os.pathsep}{FIRMAEC_JAR}",
                "ValidadorCliWrapper",
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            encoding="utf-8",
            errors="replace",
            # Prioridad baja para no dejar el equipo sin respuesta durante la revision.
            creationflags=SIN_VENTANA | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0),
        )

        def leer(proc: subprocess.Popen, destino: queue.Queue) -> None:
            for linea in proc.stdout:
                destino.put(linea)
            destino.put(None)

        threading.Thread(target=leer, args=(self._proc, self._respuestas), daemon=True).start()

    def validar(self, documento: Path) -> dict[str, Any]:
        if self._proc is None or self._proc.poll() is not None:
            self._iniciar()
        try:
            self._proc.stdin.write(f"{documento}\n")
            self._proc.stdin.flush()
            linea = self._respuestas.get(timeout=self.timeout)
        except queue.Empty:
            self.cerrar()
            return {"error": f"FirmaEC tardo mas de {self.timeout} segundos"}
        except OSError as exc:
            self.cerrar()
            return {"error": f"Se perdio la comunicacion con FirmaEC: {exc}"}
        if linea is None:
            self.cerrar()
            return {"error": "El proceso de FirmaEC se cerro inesperadamente"}
        return json.loads(linea)

    def cerrar(self) -> None:
        if self._proc is not None:
            self._proc.kill()
            self._proc.wait()
            self._proc = None


def validar_documento(documento_path: str | Path) -> dict[str, Any]:
    motor = MotorFirmaEC()
    try:
        return motor.validar(Path(documento_path).resolve())
    finally:
        motor.cerrar()


def main() -> int:
    parser = argparse.ArgumentParser(description="Valida un PDF o XML con la libreria de FirmaEC.")
    parser.add_argument("documento", help="Ruta al archivo .pdf o .xml")
    args = parser.parse_args()
    try:
        resultado = validar_documento(args.documento)
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(resultado, indent=2, ensure_ascii=False))
    return 1 if resultado.get("error") else 0


if __name__ == "__main__":
    raise SystemExit(main())
