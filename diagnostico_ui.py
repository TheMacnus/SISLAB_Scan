from pathlib import Path
from queue import Empty, SimpleQueue
from threading import Event
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
import pymysql

import base_datos as db
import diagnostico as red
import detalle_tecnico
from informe_red import detalle_etapa, generar_html, observaciones_tcp, version_servicio

DIAGNOSTICO_EN_CURSO = "Diagnóstico en curso…"
BUSQUEDA_EN_CURSO = "Buscando dispositivos con Nmap…"


class Diagnostico:
    def __init__(self, app, actor, administrador=False):
        self.app = app
        self.actor = actor
        self.administrador = administrador
        self.cancelar = Event()
        self.salida_nmap = SimpleQueue()
        self.operacion = ""
        self.interfaces_disponibles = ()
        self.ventana = tk.Toplevel(app.ventana)
        self.ventana.title("Diagnóstico de red")
        self.ventana.transient(app.ventana)
        self.ventana.geometry("920x660")
        self.ventana.minsize(720, 550)
        self.ventana.grab_set()
        self.ventana.protocol("WM_DELETE_WINDOW", self.cerrar)

        panel = ttk.Frame(self.ventana, padding=16)
        panel.pack(fill="both", expand=True)
        ttk.Label(panel, text="Diagnóstico de red", style="Titulo.TLabel").pack(anchor="w")
        self.estado = ttk.Label(panel, text="")
        self.estado.pack(anchor="w", pady=(4, 8))
        pestanas = ttk.Notebook(panel)
        pestanas.pack(fill="both", expand=True)
        inventario = ttk.Frame(pestanas, padding=10)
        escaneos = ttk.Frame(pestanas, padding=10)
        progreso = ttk.Frame(pestanas, padding=10)
        self.pestanas, self.progreso = pestanas, progreso
        self.inventario = inventario
        self.escaneos = escaneos
        pestanas.add(inventario, text="Redes y dispositivos")
        pestanas.add(escaneos, text="Escaneos e historial")
        pestanas.add(progreso, text="Progreso de Nmap")

        ttk.Label(inventario, text="Interfaces IPv4 activas").pack(anchor="w")
        self.interfaces = self.tabla(inventario, ("Adaptador", "IP del equipo", "Red"), 4)
        ttk.Label(inventario, text="Dispositivos de la red local").pack(anchor="w", pady=(8, 0))
        self.vecinos = self.tabla(inventario, ("IPv4", "MAC", "Adaptador", "Red"), 6)
        barra = ttk.Frame(inventario)
        barra.pack(fill="x", pady=8)
        self.boton(barra, "Actualizar inventario", self.actualizar)
        if administrador:
            self.boton(barra, "Buscar dispositivos con Nmap", self.buscar_dispositivos)
        self.boton(barra, "Usar IP seleccionada", lambda: self.usar_vecino(pestanas, escaneos))
        self.vecinos.bind("<Double-1>", lambda _evento: self.usar_vecino(pestanas, escaneos))

        barra_ip = ttk.Frame(escaneos)
        barra_ip.pack(fill="x", pady=(0, 8))
        self.ip = tk.StringVar()
        ttk.Label(barra_ip, text="IPv4 del dispositivo").pack(side="left", padx=(0, 8))
        entrada_ip = ttk.Entry(barra_ip, textvariable=self.ip, width=18)
        entrada_ip.pack(side="left")
        entrada_ip.bind("<Return>", lambda _evento: self.cargar_historial())
        barra_acciones = ttk.Frame(escaneos)
        barra_acciones.pack(fill="x", pady=(0, 8))
        if administrador:
            self.boton(barra_acciones, "Escanear prueba local", lambda: self.escanear(prueba_local=True))
        self.boton(barra_acciones, "Escanear con RoE", self.escanear)
        self.boton(barra_acciones, "Solo pasivo", lambda: self.escanear(solo_pasivo=True))
        ttk.Label(escaneos, text="TCP: conexión y SYN · UDP · detección de sistema operativo").pack(anchor="w")
        self.boton(barra_ip, "Buscar historial", self.cargar_historial)
        self.boton(barra_ip, "Ver todos", self.ver_todos)
        self.historial = self.tabla(
            escaneos, ("Escaneo", "IPv4", "Inicio UTC", "Red", "MAC", "Resultado", "Abiertos"), 7
        )
        self.historial.bind("<Double-1>", lambda _evento: self.ver_resultados())
        self.historial.bind("<Return>", lambda _evento: self.ver_resultados())
        self.historial_consultado = False
        pestanas.bind("<<NotebookTabChanged>>", self.al_cambiar_pestana)
        barra_informe = ttk.Frame(escaneos)
        barra_informe.pack(fill="x", pady=8)
        self.boton(barra_informe, "Ver resultados", self.ver_resultados)
        self.boton(barra_informe, "Detalle técnico", self.ver_detalle_tecnico)
        self.boton(barra_informe, "Generar informe HTML", self.exportar_informe)
        self.boton(barra_informe, "Exportar evidencias", self.exportar)
        self.resumen_etapas = ttk.Label(escaneos, wraplength=660)
        self.resumen_etapas.pack(anchor="w", pady=(0, 8))
        self.puertos = self.tabla(
            escaneos, ("Puerto", "Protocolo", "Estado", "Servicio", "Producto y versión", "Comparación TCP"), 7
        )
        self.puertos.column("Comparación TCP", width=290)
        barra_progreso = ttk.Frame(progreso)
        barra_progreso.pack(fill="x", pady=(0, 8))
        self.boton(barra_progreso, "Verificar Nmap", self.verificar_nmap)
        self.boton(barra_progreso, "Cancelar escaneo", self.cancelar_escaneo)
        marco_salida = ttk.Frame(progreso)
        marco_salida.pack(fill="both", expand=True)
        self.registro = tk.Text(marco_salida, wrap="word", state="disabled",
                                font=("Consolas", 10), background="#f5f8fb")
        desplazamiento = ttk.Scrollbar(marco_salida, command=self.registro.yview)
        self.registro.config(yscrollcommand=desplazamiento.set)
        desplazamiento.pack(side="right", fill="y")
        self.registro.pack(side="left", fill="both", expand=True)
        self.actualizar()

    @staticmethod
    def tabla(panel, columnas, alto):
        marco = ttk.Frame(panel)
        marco.pack(fill="both", expand=True)
        marco.rowconfigure(0, weight=1)
        marco.columnconfigure(0, weight=1)
        tabla = ttk.Treeview(marco, columns=columnas, show="headings", height=alto, selectmode="browse")
        barra = ttk.Scrollbar(marco, orient="vertical", command=tabla.yview)
        horizontal = ttk.Scrollbar(marco, orient="horizontal", command=tabla.xview)
        tabla.configure(yscrollcommand=barra.set, xscrollcommand=horizontal.set)
        for columna in columnas:
            tabla.heading(columna, text=columna)
            tabla.column(columna, width=120)
        tabla.grid(row=0, column=0, sticky="nsew")
        barra.grid(row=0, column=1, sticky="ns")
        horizontal.grid(row=1, column=0, sticky="ew")
        return tabla

    @staticmethod
    def llenar(tabla, filas):
        tabla.delete(*tabla.get_children())
        for fila in filas:
            tabla.insert("", "end", values=fila)

    @staticmethod
    def boton(panel, texto, accion):
        ttk.Button(panel, text=texto, command=accion).pack(side="left", padx=(5, 0))

    def tarea(self, nombre, funcion, al_terminar, *argumentos):
        if self.app.ocupado:
            return
        self.operacion = nombre
        self.estado.config(text=nombre)
        self.app.en_segundo_plano(funcion, al_terminar, self.error, self.actor, *argumentos)

    def error(self, error):
        db.registrar_incidente("diagnostico_red", self.actor, None, error)
        mensaje = str(error) if isinstance(error, red.ErrorDiagnostico) else "Revisa incidentes.log."
        if self.operacion in (DIAGNOSTICO_EN_CURSO, BUSQUEDA_EN_CURSO, "Verificando Nmap…"):
            self.leer_progreso()
            self.agregar_salida(mensaje)
        if isinstance(error, red.AlcanceRequerido) and self.administrador:
            mensaje = "Sin RoE vigente para esta IP. Usa «Escanear prueba local» para tus pruebas."
            self.pestanas.select(self.escaneos)
        self.estado.config(text=mensaje)

    def actualizar(self):
        self.tarea("Consultando redes y dispositivos…", red.inventario, self.mostrar_inventario)

    def mostrar_inventario(self, datos):
        interfaces, vecinos, aviso = datos
        self.interfaces_disponibles = interfaces
        self.llenar(self.interfaces, ((i.nombre, i.direccion.ip, i.direccion.network) for i in interfaces))
        if len(interfaces) == 1:
            self.interfaces.selection_set(self.interfaces.get_children()[0])
        self.mostrar_vecinos(vecinos)
        self.estado.config(text=aviso or f"{len(interfaces)} interfaces y {len(vecinos)} dispositivos registrados.")

    def mostrar_vecinos(self, vecinos):
        self.llenar(self.vecinos, ((v.ip, v.mac or "Sin dato", v.interfaz.nombre, v.interfaz.direccion.network)
                                  for v in vecinos))

    def buscar_dispositivos(self):
        if self.app.ocupado:
            return
        seleccion = self.interfaces.selection()
        if not seleccion:
            self.estado.config(text="Selecciona la interfaz de la red que quieres buscar.")
            return
        interfaz = self.interfaces_disponibles[self.interfaces.index(seleccion[0])]
        try:
            alcance = red.alcance_descubrimiento(interfaz)
        except red.ErrorDiagnostico as error:
            self.estado.config(text=str(error))
            return
        if not messagebox.askyesno(
            "Descubrir dispositivos",
            f"¿Confirmas que puedes buscar dispositivos en {alcance} desde {interfaz.nombre}?",
            parent=self.ventana,
        ):
            return
        self.cancelar.clear()
        self.pestanas.select(self.progreso)
        self.limpiar_salida()
        self.tarea(BUSQUEDA_EN_CURSO, red.descubrir, self.busqueda_terminada,
                   interfaz, self.cancelar, self.salida_nmap.put)
        self.seguir_progreso()

    def busqueda_terminada(self, resultado):
        alcance, vecinos = resultado
        self.leer_progreso()
        mensaje = (f"Nmap encontró {len(vecinos)} dispositivos en {alcance}. Selecciona uno para usar su IP."
                   if vecinos else f"Nmap no recibió respuestas de otros dispositivos en {alcance}.")
        self.agregar_salida(mensaje)
        self.mostrar_vecinos(vecinos)
        self.pestanas.select(self.inventario)
        self.estado.config(text=mensaje)

    def usar_vecino(self, pestanas, escaneos):
        seleccion = self.vecinos.selection()
        if seleccion and not self.app.ocupado:
            self.ip.set(self.vecinos.item(seleccion[0], "values")[0])
            pestanas.select(escaneos)
            self.cargar_historial()

    def escanear(self, solo_pasivo=False, prueba_local=False):
        if self.app.ocupado:
            return
        objetivo = self.ip.get().strip()
        confirmacion = (f"¿Confirmas que {objetivo} pertenece a tu entorno local de pruebas?"
                        if prueba_local else f"¿Confirmas que tienes autorización para escanear {objetivo}?")
        if not solo_pasivo and not messagebox.askyesno(
            "Confirmar escaneo", confirmacion,
            parent=self.ventana,
        ):
            return
        self.cancelar.clear()
        self.pestanas.select(self.progreso)
        self.limpiar_salida()
        if prueba_local:
            self.agregar_salida("Modo de prueba local · sin RoE registrado.")
        self.agregar_salida("Consultando cachés locales." if solo_pasivo else
                            "Preparando reconocimiento pasivo, DNS, TCP por conexión, TCP SYN, UDP y sistema operativo.")
        self.tarea(DIAGNOSTICO_EN_CURSO, red.escanear,
                   lambda identificador: self.escaneo_guardado(objetivo, identificador),
                   objetivo, self.cancelar, self.salida_nmap.put, solo_pasivo, prueba_local)
        self.seguir_progreso()

    def verificar_nmap(self):
        if not self.app.ocupado:
            self.limpiar_salida()
            self.tarea("Verificando Nmap…", red.verificar_nmap, self.nmap_verificado)

    def nmap_verificado(self, datos):
        ejecutable, version = datos
        self.agregar_salida(f"{version}\nEjecutable: {ejecutable}")
        self.estado.config(text="Instalación de Nmap verificada.")

    def limpiar_salida(self):
        self.registro.config(state="normal")
        self.registro.delete("1.0", "end")
        self.registro.config(state="disabled")

    def agregar_salida(self, texto):
        self.registro.config(state="normal")
        self.registro.insert("end", texto + "\n")
        lineas = int(self.registro.index("end-1c").split(".")[0])
        if lineas > 600:
            self.registro.delete("1.0", f"{lineas - 600 + 1}.0")
        self.registro.see("end")
        self.registro.config(state="disabled")

    def leer_progreso(self):
        lineas = []
        while True:
            try:
                lineas.append(self.salida_nmap.get_nowait())
            except Empty:
                break
        if lineas:
            self.agregar_salida("\n".join(lineas))

    def seguir_progreso(self):
        if not self.ventana.winfo_exists():
            return
        self.leer_progreso()
        if self.app.ocupado and self.operacion in (DIAGNOSTICO_EN_CURSO, BUSQUEDA_EN_CURSO):
            self.ventana.after(250, self.seguir_progreso)

    def cancelar_escaneo(self):
        if self.app.ocupado and self.operacion in (DIAGNOSTICO_EN_CURSO, BUSQUEDA_EN_CURSO):
            self.cancelar.set()
            self.estado.config(text="Cancelando…")

    def escaneo_guardado(self, objetivo, identificador):
        self.leer_progreso()
        self.agregar_salida(f"Intento {identificador} guardado. Consultando el resultado…")
        self.ip.set(objetivo)
        self.cargar_historial(identificador)

    def cargar_historial(self, nuevo=None):
        self.tarea("Consultando historial…", red.historial,
                   lambda filas: self.mostrar_historial(filas, nuevo), self.ip.get())

    def ver_todos(self):
        if not self.app.ocupado:
            self.ip.set("")
            self.cargar_historial()

    def al_cambiar_pestana(self, _evento):
        if (self.pestanas.select() == str(self.escaneos) and not self.historial_consultado
                and not self.app.ocupado):
            self.cargar_historial()

    def mostrar_historial(self, filas, nuevo):
        self.historial_consultado = True
        self.historial.delete(*self.historial.get_children())
        for identificador, fecha, red_local, mac, estado, total, ip in filas:
            self.historial.insert("", "end", iid=str(identificador),
                                  values=(identificador, ip, fecha, red_local, mac or "Sin dato", estado, total))
        if filas:
            seleccion = str(nuevo or filas[0][0])
            if self.historial.exists(seleccion):
                self.historial.selection_set(seleccion)
                self.historial.see(seleccion)
        self.llenar(self.puertos, ())
        self.resumen_etapas.config(text="")
        mensaje = (f"{len(filas)} escaneos. Haz doble clic para abrir uno." if filas else
                   "No hay escaneos guardados para esta búsqueda.")
        if nuevo is not None:
            resultado = next((fila[4] for fila in filas if fila[0] == nuevo), None)
            if resultado and resultado.endswith("Sin respuesta"):
                mensaje = f"Escaneo {nuevo} sin respuesta. No se pudo determinar el estado de los puertos."
                self.agregar_salida(mensaje)
            elif resultado:
                mensaje = f"Escaneo {nuevo} guardado ({resultado}). {mensaje}"
                self.agregar_salida(mensaje)
        self.estado.config(text=mensaje)

    def escaneo_seleccionado(self):
        seleccion = self.historial.selection()
        if not seleccion:
            self.estado.config(text="Selecciona un escaneo en el historial.")
            return None
        return int(self.historial.item(seleccion[0], "values")[0])

    def ver_resultados(self):
        escaneo = self.escaneo_seleccionado()
        if escaneo is not None:
            self.tarea("Consultando resultados…", red.datos_informe, self.mostrar_resultados, escaneo)

    def ver_detalle_tecnico(self):
        escaneo = self.escaneo_seleccionado()
        if escaneo is not None:
            self.tarea("Cargando evidencia técnica…", detalle_tecnico.consultar, self.mostrar_detalle_tecnico, escaneo)

    def mostrar_detalle_tecnico(self, datos):
        ventana = tk.Toplevel(self.ventana)
        ventana.title(f"Detalle técnico · Escaneo {datos['id']}")
        ventana.geometry("1020x710")
        ventana.minsize(720, 520)
        ventana.transient(self.ventana)
        ventana.grab_set()
        panel = ttk.Frame(ventana, padding=12)
        panel.pack(fill="both", expand=True)
        ip, red_local, local, interfaz, mac, fecha, estado, usuario, activo, roe = datos["equipo"]
        ttk.Label(panel, text=f"{ip} · {estado}", style="Titulo.TLabel").pack(anchor="w")
        ttk.Label(panel, text=f"Red {red_local} · {fecha} UTC · Usuario {usuario} · "
                              f"Activo {activo or 'Sin vínculo'} · RoE {roe or 'Sin vínculo'}",
                  wraplength=680).pack(anchor="w", pady=(4, 8))
        pestanas = ttk.Notebook(panel)
        pestanas.pack(fill="both", expand=True)
        for nombre, resultado, evidencia in datos["etapas"]:
            pagina = ttk.Frame(pestanas, padding=8)
            pestanas.add(pagina, text=nombre)
            campos = detalle_tecnico.datos_etapa(evidencia)
            resumen = " · ".join(f"{clave}: {valor}" for clave, valor in campos)
            conteos = " · ".join(f"{valor} {estado_puerto}" for estado_puerto, valor in evidencia.get("totales", []))
            lineas = [resultado, resumen, conteos, evidencia.get("aviso", "")]
            ttk.Label(pagina, text="\n".join(filter(None, lineas)), wraplength=665).pack(anchor="w", pady=(0, 6))
            sistemas = evidencia.get("sistemas", [])
            if sistemas:
                ttk.Label(pagina, text="Candidatos de sistema operativo").pack(anchor="w")
                self.llenar(self.tabla(pagina, ("Nombre", "Coincidencia %", "Familia y tipo"), 3), sistemas)
            grupos = evidencia.get("grupos", [])
            if grupos:
                ttk.Label(pagina, text="Puertos agrupados por Nmap").pack(anchor="w")
                self.llenar(self.tabla(pagina, ("Estado", "Cantidad", "Motivo"), 3), grupos)
            observaciones = evidencia.get("observaciones", [])
            if observaciones:
                ttk.Label(pagina, text="Puertos detallados en el XML").pack(anchor="w")
                tabla = self.tabla(pagina, ("Protocolo", "Puerto", "Estado", "Razón", "Servicio",
                                           "Versión", "Método", "Confianza"), 8)
                self.llenar(tabla, observaciones)
        if not datos["etapas"]:
            ttk.Label(panel, text="Este escaneo anterior no tiene etapas o archivos de evidencia.").pack(anchor="w")

        def cerrar_detalle():
            ventana.destroy()
            self.ventana.grab_set()

        ventana.protocol("WM_DELETE_WINDOW", cerrar_detalle)
        ttk.Button(panel, text="Cerrar", command=cerrar_detalle).pack(anchor="e", pady=(8, 0))
        self.estado.config(text=f"Detalle técnico del escaneo {datos['id']}.")

    def mostrar_resultados(self, datos):
        _, etapas, puertos = datos
        resumen = "  ·  ".join(f"{etapa}: {estado}" for etapa, estado, _ in etapas)
        resumenes = [f"{fila[0]} · {detalle_etapa(*fila)}"
                     for fila in etapas if fila[0] in ("Pasivo", "DNS", "SO")]
        self.resumen_etapas.config(text="\n".join([resumen, *resumenes]))
        self.llenar(self.puertos, (
            (puerto, protocolo.upper(), estado, servicio, version_servicio(detalle), observaciones_tcp(detalle))
            for puerto, protocolo, servicio, detalle, estado in puertos
        ))
        mensaje = ("Reconocimiento pasivo guardado." if len(etapas) == 1 and etapas[0][0] == "Pasivo"
                   else f"{sum(fila[4] == 'open' for fila in puertos)} puertos abiertos.")
        self.estado.config(text=mensaje)

    def exportar_informe(self):
        escaneo = self.escaneo_seleccionado()
        if escaneo is not None:
            self.tarea("Preparando informe…", red.datos_informe,
                       lambda datos: self.guardar_archivo(
                           escaneo, ".html", generar_html(escaneo, datos).encode("utf-8")
                       ), escaneo)

    def exportar(self):
        escaneo = self.escaneo_seleccionado()
        if escaneo is not None:
            self.tarea("Preparando evidencias…", red.evidencias,
                       lambda zip_xml: self.guardar_archivo(escaneo, ".zip", zip_xml), escaneo)

    def guardar_archivo(self, escaneo, extension, contenido):
        ruta = filedialog.asksaveasfilename(parent=self.ventana, defaultextension=extension,
                                             initialfile=f"escaneo-{escaneo}{extension}")
        if ruta:
            try:
                Path(ruta).write_bytes(contenido)
            except OSError as error:
                self.error(error)
                return
            try:
                db.registrar_evento(self.actor, "exportar_diagnostico", escaneo, Path(ruta).name)
            except pymysql.MySQLError as error:
                db.registrar_incidente("exportar_diagnostico", self.actor, escaneo, error)
                self.estado.config(text="Archivo guardado. El evento quedó pendiente en incidentes.log.")
            else:
                self.estado.config(text="Archivo guardado.")
        else:
            self.estado.config(text="Exportación cancelada.")

    def cerrar(self):
        if self.app.ocupado:
            self.cancelar_escaneo()
            return
        self.ventana.destroy()
