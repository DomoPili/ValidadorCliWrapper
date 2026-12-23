# ValidadorCliWrapper (FICA)

Revisión por lotes de firmas electrónicas (PDF/XML) con la librería oficial de FirmaEC, con
detección de documentos escaneados que solo muestran el sello de la firma.

## Uso
Doble clic en `Revision_Firmas.bat`:

1. Agregar las carpetas (se revisan también sus subcarpetas).
2. Pulsar **REALIZAR REVISIÓN**.

Se genera:
- `Reporte_Firmas_<carpeta>.xlsx` dentro de cada carpeta que tenga documentos (evidencia).
- `Reporte_General_Firmas_<fecha>.xlsx` y `resultados_firmas.json` en la carpeta de salida.

Se necesita conexión a internet para consultar la revocación de los certificados.

## Estados
| Estado | Significado |
|---|---|
| VÁLIDO | Firmas correctas según FirmaEC y documento sin cambios posteriores |
| NO VÁLIDO | Firma alterada, certificado no vigente, revocado o no reconocido, o documento modificado |
| NO VÁLIDO (sello escaneado) | Se ve el sello de firma, pero el archivo no está firmado digitalmente |
| REVISAR | Revocación sin verificar, QR ilegible, alerta de FirmaEC o sello de una persona que no firmó |
| SIN FIRMA DIGITAL | No tiene firma ni sello |
| ERROR | No se pudo abrir o procesar |

### Límites de la detección de sellos
En pruebas con sellos reales degradados artificialmente se detectaron todos a 300 y 200 dpi,
30 de 38 en fotocopia blanco y negro de mala calidad (quedan como REVISAR) y ninguno a 150 dpi.
Un documento muy borroso puede aparecer como SIN FIRMA DIGITAL.

## Requisitos
- Windows
- Java JDK 17 (se usa `javac`)
- FirmaEC instalado en `C:\Program Files\FirmaEC` (probado con la librería 5.3.0)
- Python 3.10+
- Tesseract OCR con idioma español (opcional; sin él solo se leen códigos QR en los escaneos)

## Instalación
```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## Generar el paquete para otra computadora
```powershell
.\.venv\Scripts\python.exe -m pip install pyinstaller
powershell -ExecutionPolicy Bypass -File .\empaquetar.ps1
```
Crea `dist\RevisionFirmas.zip`, que incluye Python, Tesseract y la librería y el Java del FirmaEC
instalado en esta computadora. La otra computadora no necesita instalar nada. Para actualizar la
versión de FirmaEC del paquete, actualícela aquí y vuelva a generarlo.
Instrucciones para quien lo recibe: `LEEME.txt`.

## Línea de comandos
```powershell
.\.venv\Scripts\python.exe src\python\batch_validador.py "C:\ruta\carpeta" -o C:\ruta\salida
.\.venv\Scripts\python.exe src\python\validador_firmaec.py C:\ruta\archivo.pdf
```

## Si FirmaEC se actualiza
El puente Java se vuelve a compilar solo. Si la librería cambia de forma incompatible, el
programa lo avisa al iniciar la revisión y hay que ajustar
`src/java/main/ValidadorCliWrapper.java`.

## Estructura
- `src/java/main/ValidadorCliWrapper.java`: puente con la librería de FirmaEC
- `src/python/app.py`: interfaz gráfica
- `src/python/analizador.py`: orquesta la revisión y decide el estado de cada documento
- `src/python/detector_visual.py`: sellos de firma en escaneos
- `src/python/reportes.py`: archivos Excel
- `src/python/clasificador_pdf.py`: tipo de documento
