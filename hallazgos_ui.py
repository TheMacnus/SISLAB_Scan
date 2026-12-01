import tkinter as tk
from tkinter import messagebox, ttk

import base_datos as db
import hallazgos as datos
from inventario import listar_activos
from inventario_ui import Formulario, Inventario


class Hallazgos:
    def __init__(self, app, actor):
        self.app, self.actor = app, actor
        self.filas = {}
        self.ventana = tk.Toplevel(app.ventana)
        self.ventana.title("Clasificación de vulnerabilidades")
        self.ventana.geometry("1060x620")
        self.ventana.transient(app.ventana)
        self.ventana.grab_set()
        panel = ttk.Frame(self.ventana, padding=15)
        panel.pack(fill="both", expand=True)
        ttk.Label(panel, text="Hallazgos de vulnerabilidades", style="Titulo.TLabel").pack(anchor="w")
        ttk.Label(panel, text="La severidad se calcula con el puntaje CVSS v3.1.").pack(anchor="w", pady=8)
        self.tabla = Inventario.tabla(
            panel, ("Activo", "Hallazgo", "CVE", "CVSS", "Verificación", "Automática", "Aplicada"), 12
        )
        barra = ttk.Frame(panel)
        barra.pack(fill="x", pady=10)
        Inventario.boton(barra, "Registrar hallazgo", lambda: self.editar(None))
        Inventario.boton(barra, "Editar o ajustar severidad", self.editar_seleccion)
        self.actualizar()

    def ejecutar(self, funcion, *argumentos):
        try:
            return funcion(self.actor, *argumentos)
        except db.ErrorGestion as error:
            messagebox.showerror("Hallazgos", str(error), parent=self.ventana)
        except db.pymysql.MySQLError as error:
            db.registrar_incidente("hallazgos", self.actor, None, error)
            messagebox.showerror("Hallazgos", "No se completó la operación.", parent=self.ventana)

    def actualizar(self):
        filas = self.ejecutar(datos.listar)
        if filas is None:
            return
        self.filas = {fila[0]: fila for fila in filas}
        self.tabla.delete(*self.tabla.get_children())
        for identificador, _, titulo, cve, cvss, _, estado, manual, _, codigo in filas:
            automatica = datos.clasificar(cvss)
            self.tabla.insert("", "end", iid=str(identificador), values=(
                codigo, titulo, cve or "—", cvss if cvss is not None else "—",
                estado, automatica, f"{manual} (manual)" if manual else automatica,
            ))

    def editar_seleccion(self):
        seleccion = self.tabla.selection()
        if seleccion:
            self.editar(self.filas[int(seleccion[0])])
        else:
            messagebox.showinfo("Hallazgos", "Selecciona un hallazgo.", parent=self.ventana)

    def editar(self, fila):
        activos = self.ejecutar(listar_activos)
        if activos is None:
            return
        opciones = {f"{activo[1]} · {activo[2]}": activo[0] for activo in activos}
        if not opciones:
            messagebox.showinfo("Hallazgos", "Registra primero un activo en el inventario.", parent=self.ventana)
            return
        if fila:
            _, activo, titulo, cve, puntaje, evidencia, estado, manual, motivo, _ = fila
            etiqueta = next(nombre for nombre, valor in opciones.items() if valor == activo)
        else:
            etiqueta = next(iter(opciones))
            titulo, cve, puntaje, evidencia, estado, manual, motivo = "", "", None, "", "Pendiente", None, ""
        campos = (
            ("Activo", etiqueta, tuple(opciones)),
            ("Título", titulo, None),
            ("CVE (opcional)", cve, None),
            ("Puntaje CVSS v3.1", "" if puntaje is None else str(puntaje), None),
            ("Evidencia o referencia", evidencia, None),
            ("Verificación", estado, datos.ESTADOS),
            ("Severidad aplicada", manual or "Automática", ("Automática", *datos.SEVERIDADES)),
            ("Motivo del ajuste", motivo, None),
        )
        while True:
            dialogo = Formulario(self.ventana, "Datos del hallazgo", campos)
            self.ventana.grab_set()
            if not dialogo.result:
                return
            etiqueta, titulo, cve, puntaje, evidencia, estado, manual, motivo = dialogo.result
            resultado = self.ejecutar(
                datos.guardar, fila[0] if fila else None, opciones[etiqueta], titulo, cve, puntaje,
                evidencia, estado, "" if manual == "Automática" else manual, motivo,
            )
            if resultado is not None:
                self.actualizar()
                return
            campos = [(campo, valor, opciones_campo) for (campo, _, opciones_campo), valor
                      in zip(campos, dialogo.result)]


class Auditoria:
    def __init__(self, app, actor):
        self.app, self.actor = app, actor
        self.filas = ()
        self.detalles = {}
        self.ventana = tk.Toplevel(app.ventana)
        self.ventana.title("Auditoría de actividad")
        self.ventana.geometry("1020x640")
        self.ventana.transient(app.ventana)
        self.ventana.grab_set()
        self.ventana.protocol("WM_DELETE_WINDOW", self.cerrar)
        panel = ttk.Frame(self.ventana, padding=15)
        panel.pack(fill="both", expand=True)
        ttk.Label(panel, text="Auditoría de actividad", style="Titulo.TLabel").pack(anchor="w")
        barra = ttk.Frame(panel)
        barra.pack(fill="x", pady=10)
        ttk.Label(barra, text="Buscar usuario, acción o ID").pack(side="left")
        self.filtro = tk.StringVar(master=barra)
        ttk.Entry(barra, textvariable=self.filtro).pack(side="left", padx=8)
        ttk.Button(barra, text="Actualizar", command=self.actualizar).pack(side="right")
        self.tabla = Inventario.tabla(panel, ("Evento", "Fecha", "Usuario", "Acción", "Objeto"), 8)
        self.tabla.bind("<<TreeviewSelect>>", self.ver_detalle)
        self.detalle = tk.Text(panel, height=10, wrap="word", state="disabled")
        self.detalle.pack(fill="both", expand=True, pady=(10, 0))
        self.estado = ttk.Label(panel)
        self.estado.pack(anchor="w")
        self.filtro.trace_add("write", self.mostrar)
        self.actualizar()

    def actualizar(self):
        if not self.app.ocupado:
            self.app.en_segundo_plano(datos.listar_auditoria, self.cargar, self.error, self.actor)

    def cargar(self, filas):
        self.filas = filas
        self.detalles = {str(fila[0]): fila[-1] for fila in filas}
        self.estado.config(text=f"{len(filas)} eventos guardados.")
        self.mostrar()

    def mostrar(self, *_):
        filtro = self.filtro.get().strip().casefold()
        self.tabla.delete(*self.tabla.get_children())
        for fila in self.filas:
            if not filtro or any(filtro in str(celda).casefold() for celda in fila[:-1]):
                self.tabla.insert("", "end", iid=str(fila[0]), values=fila[:-1])
        self.ver_detalle()

    def ver_detalle(self, *_):
        seleccion = self.tabla.selection()
        self.detalle.config(state="normal")
        self.detalle.delete("1.0", "end")
        if seleccion:
            self.detalle.insert("1.0", self.detalles[seleccion[0]])
        self.detalle.config(state="disabled")

    def error(self, error):
        self.estado.config(text=str(error) if isinstance(error, db.ErrorGestion)
                           else "No se pudo consultar la auditoría.")

    def cerrar(self):
        if not self.app.ocupado:
            self.ventana.destroy()
