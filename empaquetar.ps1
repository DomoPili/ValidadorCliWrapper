# Genera dist\RevisionFirmas.zip para usar en una computadora sin nada instalado.
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$python = ".\.venv\Scripts\python.exe"
$tesseract = "C:\Program Files\Tesseract-OCR"
$firmaec = "C:\Program Files\FirmaEC"
$paquete = "dist\RevisionFirmas"

# Compila el puente Java con el JDK de esta computadora
& $python -c "import sys; sys.path.insert(0, 'src/python'); from validador_firmaec import compilar_wrapper; compilar_wrapper()"
if ($LASTEXITCODE) { throw "No se pudo compilar el puente Java" }

& $python -m PyInstaller --noconfirm --clean --windowed --name RevisionFirmas --paths src\python `
    --distpath dist --workpath build\pyinstaller --specpath build\pyinstaller src\python\app.py
if ($LASTEXITCODE) { throw "PyInstaller fallo" }

New-Item -ItemType Directory -Force "$paquete\build", "$paquete\tesseract\tessdata" | Out-Null
Copy-Item build\ValidadorCliWrapper*.class "$paquete\build"
Copy-Item "$tesseract\tesseract.exe", "$tesseract\*.dll" "$paquete\tesseract"
foreach ($dato in "spa.traineddata", "eng.traineddata", "osd.traineddata", "configs", "tessconfigs") {
    Copy-Item -Recurse "$tesseract\tessdata\$dato" "$paquete\tesseract\tessdata"
}
New-Item -ItemType Directory -Force "$paquete\firmaec" | Out-Null
Copy-Item "$firmaec\cliente-jar-with-dependencies.jar" "$paquete\firmaec"
Copy-Item -Recurse "$firmaec\jre" "$paquete\firmaec"
Copy-Item LEEME.txt $paquete

# Compress-Archive falla con los archivos de solo lectura del Java
Add-Type -AssemblyName System.IO.Compression.FileSystem
Remove-Item dist\RevisionFirmas.zip -ErrorAction SilentlyContinue
[IO.Compression.ZipFile]::CreateFromDirectory("$PSScriptRoot\$paquete", "$PSScriptRoot\dist\RevisionFirmas.zip", "Optimal", $true)
