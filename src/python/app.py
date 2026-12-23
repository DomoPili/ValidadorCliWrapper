"""Interfaz grafica para la revision de firmas."""

from __future__ import annotations

import ctypes
import multiprocessing
import os
import queue
import sys
import threading
import tkinter as tk
import traceback
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from analizador import (
    ERROR, ESTADOS, NO_VALIDO, REVISAR, SELLO_COPIADO, SIN_FIRMA, VALIDO,
    Documento, Resultado, RevisionCancelada, revisar,
)

COLORES = {
    VALIDO: "#d1fae5",
    NO_VALIDO: "#fecaca",
    SELLO_COPIADO: "#fca5a5",
    REVISAR: "#fef3c7",
    SIN_FIRMA: "#f3f4f6",
    ERROR: "#fbcfe8",
}
TODOS = "Todos"


class Aplicacion(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("Revisión de firmas electrónicas - FirmaEC")
        self.geometry("1150x760")
        self.minsize(900, 620)
        self.escala = self.winfo_fpixels("1i") / 96
        ttk.Style(self).configure("Treeview", rowheight=int(22 * self.escala))
        ttk.Style(self).configure("Principal.TButton", font=("Segoe UI", 11, "bold"), padding=8)

        self.carpetas: list[Path] = []
        self.resultado: Resultado | None = None
        self.filas: dict[str, Documento] = {}
        self.cola: queue.Queue = queue.Queue()
        self.cancelar = threading.Event()
        self.trabajando = False

        self.salida = tk.StringVar()
        self.buscar_sellos = tk.BooleanVar(value=True)
        self.usar_ocr = tk.BooleanVar(value=True)
        self.por_carpeta = tk.BooleanVar(value=True)
        self.filtro = tk.StringVar(value=TODOS)
        self.estado = tk.StringVar(value="Agregue las carpetas a revisar.")

        self._construir()
        self.protocol("WM_DELETE_WINDOW", self._salir)

    # ------------------------------------------------------------ interfaz
    def _construir(self) -> None:
        cuerpo = ttk.Frame(self, padding=10)
        cuerpo.pack(fill="both", expand=True)

        marco = ttk.LabelFrame(cuerpo, text="1. Carpetas a revisar (incluyen sus subcarpetas)", padding=8)
        marco.pack(fill="x")
        self.lista = tk.Listbox(marco, height=5, selectmode="extended", activestyle="none")
        self.lista.pack(side="left", fill="both", expand=True)
        botones = ttk.Frame(marco)
        botones.pack(side="left", fill="y", padx=(8, 0))
        self.botones_carpeta = []
        for texto, accion in (
            ("Agregar carpeta...", self._agregar),
            ("Elegir varias subcarpetas...", self._agregar_varias),
            ("Quitar seleccionadas", self._quitar),
            ("Limpiar lista", self._limpiar),
        ):
            boton = ttk.Button(botones, text=texto, command=accion)
            boton.pack(fill="x", pady=1)
            self.botones_carpeta.append(boton)

        opciones = ttk.LabelFrame(cuerpo, text="2. Opciones", padding=8)
        opciones.pack(fill="x", pady=(8, 0))
        fila = ttk.Frame(opciones)
        fila.pack(fill="x")
        ttk.Label(fila, text="Guardar el reporte general en:").pack(side="left")
        ttk.Entry(fila, textvariable=self.salida).pack(side="left", fill="x", expand=True, padx=6)
        ttk.Button(fila, text="Cambiar...", command=self._elegir_salida).pack(side="left")
        fila = ttk.Frame(opciones)
        fila.pack(fill="x", pady=(6, 0))
        for texto, variable in (
            ("Crear un Excel de evidencia en cada carpeta", self.por_carpeta),
            ("Buscar sellos de firma en escaneos y copias", self.buscar_sellos),
            ("Leer también el texto de las imágenes (OCR, más lento)", self.usar_ocr),
        ):
            ttk.Checkbutton(fila, text=texto, variable=variable).pack(side="left", padx=(0, 18))

        acciones = ttk.Frame(cuerpo)
        acciones.pack(fill="x", pady=8)
        self.boton_revisar = ttk.Button(acciones, text="REALIZAR REVISIÓN", style="Principal.TButton",
                                        command=self._iniciar)
        self.boton_revisar.pack(side="left")
        self.boton_cancelar = ttk.Button(acciones, text="Cancelar", command=self._cancelar, state="disabled")
        self.boton_cancelar.pack(side="left", padx=8)
        avance = ttk.Frame(acciones)
        avance.pack(side="left", fill="x", expand=True)
        self.barra = ttk.Progressbar(avance, mode="determinate")
        self.barra.pack(fill="x")
        ttk.Label(avance, textvariable=self.estado).pack(anchor="w")

        resultados = ttk.LabelFrame(cuerpo, text="3. Resultados (doble clic abre el documento)", padding=8)
        resultados.pack(fill="both", expand=True)
        barra = ttk.Frame(resultados)
        barra.pack(fill="x", pady=(0, 6))
        self.contadores: dict[str, tk.Label] = {}
        for nombre in ESTADOS:
            etiqueta = tk.Label(barra, text=f"{nombre}: 0", bg=COLORES[nombre], padx=8, pady=3, cursor="hand2")
            etiqueta.pack(side="left", padx=(0, 4))
            etiqueta.bind("<Button-1>", lambda _e, n=nombre: self._filtrar(n))
            self.contadores[nombre] = etiqueta

        barra = ttk.Frame(resultados)
        barra.pack(fill="x", pady=(0, 6))
        ttk.Label(barra, text="Mostrar:").pack(side="left")
        combo = ttk.Combobox(barra, textvariable=self.filtro, values=(TODOS, *ESTADOS), state="readonly", width=30)
        combo.pack(side="left", padx=6)
        combo.bind("<<ComboboxSelected>>", lambda _e: self._mostrar())
        self.boton_reporte = ttk.Button(barra, text="Abrir reporte general", state="disabled",
                                        command=lambda: self._abrir(self.resultado.reporte_general))
        self.boton_reporte.pack(side="right")
        self.boton_carpeta = ttk.Button(barra, text="Abrir carpeta del documento", command=self._abrir_carpeta)
        self.boton_carpeta.pack(side="right", padx=6)

        tabla = ttk.Frame(resultados)
        tabla.pack(fill="both", expand=True)
        columnas = ("estado", "carpeta", "archivo", "firmas", "observacion")
        self.tabla = ttk.Treeview(tabla, columns=columnas, show="headings")
        for col, titulo, ancho, estira in (
            ("estado", "Estado", 190, False),
            ("carpeta", "Carpeta", 220, False),
            ("archivo", "Archivo", 300, False),
            ("firmas", "Firmas", 55, False),
            ("observacion", "Observación", 700, True),
        ):
            self.tabla.heading(col, text=titulo)
            self.tabla.column(col, width=int(ancho * self.escala), stretch=estira)
        for nombre, color in COLORES.items():
            self.tabla.tag_configure(nombre, background=color)
        vertical = ttk.Scrollbar(tabla, orient="vertical", command=self.tabla.yview)
        horizontal = ttk.Scrollbar(tabla, orient="horizontal", command=self.tabla.xview)
        self.tabla.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
        self.tabla.grid(row=0, column=0, sticky="nsew")
        vertical.grid(row=0, column=1, sticky="ns")
        horizontal.grid(row=1, column=0, sticky="ew")
        tabla.rowconfigure(0, weight=1)
        tabla.columnconfigure(0, weight=1)
        self.tabla.bind("<Double-1>", self._abrir_documento)

    # ------------------------------------------------------------ carpetas
    def _añadir(self, rutas) -> None:
        for ruta in rutas:
            ruta = Path(ruta).resolve()
            if any(ruta == c or c in ruta.parents for c in self.carpetas):
                continue
            self.carpetas = [c for c in self.carpetas if ruta not in c.parents] + [ruta]
        self._refrescar_lista()

    def _refrescar_lista(self) -> None:
        self.lista.delete(0, "end")
        for carpeta in self.carpetas:
            self.lista.insert("end", str(carpeta))
        if self.carpetas and not self.salida.get():
            self.salida.set(str(self.carpetas[0]))
        self.estado.set(f"{len(self.carpetas)} carpeta(s) seleccionada(s).")

    def _agregar(self) -> None:
        ruta = filedialog.askdirectory(title="Seleccione una carpeta", mustexist=True)
        if ruta:
            self._añadir([ruta])

    def _agregar_varias(self) -> None:
        base = filedialog.askdirectory(title="Carpeta que contiene las carpetas", mustexist=True)
        if not base:
            return
        hijas = sorted((p for p in Path(base).iterdir() if p.is_dir()), key=lambda p: p.name.lower())
        if not hijas:
            messagebox.showinfo("Sin subcarpetas", "Esa carpeta no tiene subcarpetas.")
            return
        ventana = tk.Toplevel(self)
        ventana.title("Elija las carpetas")
        ventana.geometry("420x480")
        ventana.transient(self)
        ventana.grab_set()
        ttk.Label(ventana, text="Clic para marcar o desmarcar:", padding=6).pack(anchor="w")
        lista = tk.Listbox(ventana, selectmode="multiple", activestyle="none")
        for p in hijas:
            lista.insert("end", p.name)
        lista.pack(fill="both", expand=True, padx=6)

        def aceptar() -> None:
            self._añadir(hijas[i] for i in lista.curselection())
            ventana.destroy()

        barra = ttk.Frame(ventana, padding=6)
        barra.pack(fill="x")
        ttk.Button(barra, text="Marcar todas", command=lambda: lista.selection_set(0, "end")).pack(side="left")
        ttk.Button(barra, text="Agregar", command=aceptar).pack(side="right")

    def _quitar(self) -> None:
        for i in reversed(self.lista.curselection()):
            del self.carpetas[i]
        self._refrescar_lista()

    def _limpiar(self) -> None:
        self.carpetas.clear()
        self.salida.set("")
        self._refrescar_lista()

    def _elegir_salida(self) -> None:
        ruta = filedialog.askdirectory(title="Carpeta para el reporte general")
        if ruta:
            self.salida.set(str(Path(ruta).resolve()))

    # ------------------------------------------------------------ revision
    def _bloquear(self, trabajando: bool) -> None:
        self.trabajando = trabajando
        for boton in (self.boton_revisar, *self.botones_carpeta):
            boton.configure(state="disabled" if trabajando else "normal")
        self.boton_cancelar.configure(state="normal" if trabajando else "disabled")

    def _iniciar(self) -> None:
        if not self.carpetas:
            messagebox.showwarning("Falta seleccionar", "Agregue al menos una carpeta.")
            return
        self.cancelar.clear()
        self.resultado = None
        self.boton_reporte.configure(state="disabled")
        self._mostrar()
        self._bloquear(True)
        parametros = dict(
            carpetas=list(self.carpetas),
            carpeta_salida=self.salida.get().strip() or None,
            buscar_sellos=self.buscar_sellos.get(),
            usar_ocr=self.usar_ocr.get(),
            reporte_por_carpeta=self.por_carpeta.get(),
        )
        threading.Thread(target=self._trabajo, args=(parametros,), daemon=True).start()
        self.after(100, self._atender)

    def _trabajo(self, parametros: dict) -> None:
        try:
            resultado = revisar(
                **parametros,
                progreso=lambda *a: self.cola.put(("progreso", a)),
                cancelar=self.cancelar,
            )
            self.cola.put(("fin", resultado))
        except RevisionCancelada:
            self.cola.put(("cancelado", None))
        except Exception as exc:
            if sys.stderr:  # el ejecutable no tiene consola
                traceback.print_exc()
            self.cola.put(("error", f"{type(exc).__name__}: {exc}"))

    def _atender(self) -> None:
        try:
            while True:
                tipo, dato = self.cola.get_nowait()
                if tipo == "progreso":
                    hechos, total, mensaje = dato
                    self.barra.configure(maximum=max(total, 1), value=hechos)
                    self.estado.set(f"{hechos * 100 // max(total, 1)} %  -  {mensaje}")
                    continue
                self._bloquear(False)
                if tipo == "fin":
                    self._terminar(dato)
                elif tipo == "cancelado":
                    self.estado.set("Revisión cancelada. No se generaron reportes.")
                else:
                    self.estado.set("La revisión falló.")
                    messagebox.showerror("Error en la revisión", dato)
                return
        except queue.Empty:
            self.after(100, self._atender)

    def _terminar(self, resultado: Resultado) -> None:
        self.resultado = resultado
        self.filtro.set(TODOS)
        self._mostrar()
        self.boton_reporte.configure(state="normal")
        mensaje = (f"Revisados {len(resultado.documentos)} documentos. "
                   f"Excel en {len(resultado.reportes_carpeta)} carpeta(s).")
        self.estado.set(mensaje)
        extra = "\n\n" + "\n".join(resultado.avisos[:8]) if resultado.avisos else ""
        messagebox.showinfo("Revisión terminada",
                            f"{mensaje}\n\nReporte general:\n{resultado.reporte_general}{extra}")

    def _cancelar(self) -> None:
        self.cancelar.set()
        self.estado.set("Cancelando...")

    # ------------------------------------------------------------ resultados
    def _filtrar(self, estado: str) -> None:
        self.filtro.set(TODOS if self.filtro.get() == estado else estado)
        self._mostrar()

    def _mostrar(self) -> None:
        self.tabla.delete(*self.tabla.get_children())
        self.filas.clear()
        resumen = self.resultado.resumen() if self.resultado else {}
        for nombre, etiqueta in self.contadores.items():
            etiqueta.configure(text=f"{nombre}: {resumen.get(nombre, 0)}")
        if not self.resultado:
            return
        for doc in self.resultado.documentos:
            if self.filtro.get() not in (TODOS, doc.estado):
                continue
            fila = self.tabla.insert("", "end", tags=(doc.estado,), values=(
                doc.estado, doc.carpeta, doc.nombre, len(doc.firmas), doc.observacion))
            self.filas[fila] = doc

    def _abrir(self, ruta: Path) -> None:
        try:
            os.startfile(ruta)
        except OSError as exc:
            messagebox.showerror("No se pudo abrir", str(exc))

    def _abrir_documento(self, evento) -> None:
        doc = self.filas.get(self.tabla.identify_row(evento.y))
        if doc:
            self._abrir(doc.ruta)

    def _abrir_carpeta(self) -> None:
        seleccion = self.tabla.selection()
        if seleccion:
            self._abrir(self.filas[seleccion[0]].ruta.parent)

    def _salir(self) -> None:
        if self.trabajando and not messagebox.askyesno("Revisión en curso", "¿Cancelar la revisión y salir?"):
            return
        self.cancelar.set()
        self.destroy()


def main() -> None:
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except (AttributeError, OSError):
        pass
    if len(sys.argv) > 2 and sys.argv[1] == "--revisar":  # sin ventana: RevisionFirmas.exe --revisar CARPETA...
        revisar(sys.argv[2:])
        return
    Aplicacion().mainloop()


if __name__ == "__main__":
    multiprocessing.freeze_support()
    main()
