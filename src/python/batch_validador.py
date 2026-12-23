"""La misma revision de la interfaz grafica, desde la linea de comandos."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from analizador import revisar


def main() -> int:
    parser = argparse.ArgumentParser(description="Revisa las firmas de todas las carpetas indicadas.")
    parser.add_argument("carpetas", nargs="+", type=Path, help="Carpetas a revisar (incluye subcarpetas).")
    parser.add_argument("-o", "--output", type=Path, help="Carpeta del reporte general (por defecto la primera).")
    parser.add_argument("--sin-sellos", action="store_true", help="No buscar sellos de firma en escaneos.")
    parser.add_argument("--sin-ocr", action="store_true", help="En escaneos buscar solo códigos QR.")
    parser.add_argument("--sin-reporte-por-carpeta", action="store_true", help="Solo el reporte general.")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    def progreso(hechos: int, total: int, mensaje: str) -> None:
        if hechos % 50 == 0 or hechos == total:
            print(f"[{hechos}/{total}] {mensaje}", flush=True)

    resultado = revisar(
        args.carpetas,
        carpeta_salida=args.output,
        buscar_sellos=not args.sin_sellos,
        usar_ocr=not args.sin_ocr,
        reporte_por_carpeta=not args.sin_reporte_por_carpeta,
        progreso=progreso,
    )
    for estado, cantidad in resultado.resumen().items():
        print(f"{estado}: {cantidad}")
    for aviso in resultado.avisos:
        print(f"AVISO: {aviso}")
    print(f"Reportes por carpeta: {len(resultado.reportes_carpeta)}")
    print(f"Reporte general: {resultado.reporte_general}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
