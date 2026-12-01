import tkinter as tk
from tkinter import messagebox, simpledialog, ttk

import pymysql

import base_datos as db
import inventario as datos


class Formulario(simpledialog.Dialog):
    def __init__(self, padre, titulo, campos, opciones=(), activar=False):
        self.campos, self.opciones, self.activar = campos, opciones, activar
        super().__init__(padre, titulo)

    def body(self, panel):
        self.variables = []
        foco = None
        for fila, (nombre, valor, opciones) in enumerate(self.campos):
            ttk.Label(panel, text=nombre).grid(row=fila, column=0, sticky="w", padx=5, pady=4)
            variable = tk.StringVar(master=panel, value=valor)
            self.variables.append(variable)
            if opciones:
                control = ttk.Combobox(panel, textvariable=variable, values=opciones,
                                       state="readonly", width=34)
            else:
                control = ttk.Entry(panel, textvariable=variable, width=38)
            control.grid(row=fila, column=1, sticky="ew", padx=5, pady=4)
            if foco is None:
                foco = control
        self.marcas = {}
        for fila, opcion in enumerate(self.opciones, len(self.campos)):
            marca = tk.BooleanVar(master=panel)
            self.marcas[opcion] = marca
            ttk.Checkbutton(panel, text=opcion, variable=marca).grid(row=fila, columnspan=2, sticky="w")
        self.activo = None
        if self.activar:
            self.activo = tk.BooleanVar(master=panel, value=self.activar[0])
            ttk.Checkbutton(panel, text="Activo vigente", variable=self.activo).grid(
                row=len(self.campos), columnspan=2, sticky="w"
            )
        return foco

    def apply(self):
        valores = tuple(variable.get() for variable in self.variables)
        if self.opciones:
            valores += (tuple(opcion for opcion, marca in self.marcas.items() if marca.get()),)
        if self.activo is not None:
            valores += (self.activo.get(),)
        self.result = valores


class RegistroRoE(Formulario):
    def __init__(self, padre, activos):
        self.activos = activos
        super().__init__(padre, "Registrar RoE", (("Sede", "", None),
                         ("Referencia del documento firmado", "", None)))

    def body(self, panel):
        foco = super().body(panel)
        ttk.Label(panel, text="Activos incluidos").grid(row=2, columnspan=2, sticky="w", pady=(8, 0))
        lista = ttk.Frame(panel)
        lista.grid(row=3, columnspan=2, sticky="ew")
        self.lista = tk.Listbox(lista, selectmode="multiple", height=12, exportselection=False)
        barra = ttk.Scrollbar(lista, command=self.lista.yview)
        self.lista.configure(yscrollcommand=barra.set)
        barra.pack(side="right", fill="y")
        self.lista.pack(side="left", fill="both", expand=True)
        for activo in self.activos:
            self.lista.insert("end", f"{activo[1]} · {activo[2]}")
        return foco

    def validate(self):
        if not self.lista.curselection():
            messagebox.showinfo("Registrar RoE", "Selecciona al menos un activo.", parent=self)
            return False
        return True

    def apply(self):
        super().apply()
        self.result += (tuple(self.activos[indice][0] for indice in self.lista.curselection()),)


class Inventario:
    def __init__(self, padre, actor, administrador):
        self.actor = actor
        self.activos = {}
        self.alcances = {}
        self.ventana = tk.Toplevel(padre)
        self.ventana.title("Inventario y alcance autorizado")
        self.ventana.geometry("1060x730")
        self.ventana.minsize(760, 550)
        self.ventana.transient(padre)
        self.ventana.grab_set()
        panel = ttk.Frame(self.ventana, padding=12)
        panel.pack(fill="both", expand=True)
        ttk.Label(panel, text="Activos del inventario", style="Titulo.TLabel").pack(anchor="w")
        self.tabla_activos = self.tabla(panel, ("Código", "Activo", "IPv4", "Criticidad", "Responsable",
                                               "Vigencia", "Diagnóstico"), 6)
        self.tabla_activos.bind("<<TreeviewSelect>>", self.mostrar_activo)
        self.resumen = ttk.Label(panel, wraplength=720)
        self.resumen.pack(anchor="w", pady=5)
        barra = ttk.Frame(panel)
        barra.pack(fill="x")
        if administrador:
            self.boton(barra, "Registrar activo", self.nuevo_activo)
            self.boton(barra, "Editar activo", self.editar_activo)
            self.boton(barra, "Registrar RoE", self.nuevo_roe)
            self.boton(barra, "Registrar autorización", self.nuevo_alcance)
            self.boton(barra, "Revocar autorización", self.revocar)
        self.boton(barra, "Ver detalle del RoE", self.mostrar_alcance)
        self.boton(barra, "Actualizar", self.actualizar)
        pestanas = ttk.Notebook(panel)
        pestanas.pack(fill="both", expand=True, pady=(8, 0))
        alcance = ttk.Frame(pestanas, padding=5)
        historial = ttk.Frame(pestanas, padding=5)
        documentos = ttk.Frame(pestanas, padding=5)
        pestanas.add(alcance, text="Autorizaciones por IP")
        pestanas.add(historial, text="Historial por activo")
        pestanas.add(documentos, text="RoE por sede")
        barra_ip = ttk.Frame(alcance)
        barra_ip.pack(fill="x", pady=(0, 6))
        self.filtro_ip = tk.StringVar(master=barra_ip)
        self.busqueda_ip = ""
        ttk.Label(barra_ip, text="IPv4 o prefijo").pack(side="left", padx=(0, 6))
        entrada_ip = ttk.Entry(barra_ip, textvariable=self.filtro_ip, width=19)
        entrada_ip.pack(side="left", padx=(0, 8))
        entrada_ip.bind("<Return>", lambda _evento: self.buscar_autorizaciones())
        self.boton(barra_ip, "Buscar IP", self.buscar_autorizaciones)
        self.boton(barra_ip, "Limpiar", self.limpiar_busqueda_ip)
        self.estado_busqueda = ttk.Label(barra_ip)
        self.estado_busqueda.pack(side="left", padx=6)
        self.tabla_alcance = self.tabla(
            alcance, ("IPv4", "Activo", "Subred", "RoE", "Desde", "Hasta", "Estado"), 8
        )
        self.tabla_historial = self.tabla(
            historial, ("Escaneo", "IPv4", "Inicio UTC", "Resultado", "RoE"), 8
        )
        self.tabla_roes = self.tabla(documentos, ("Código RoE", "Sede", "Documento firmado", "Activos"), 8)
        self.tabla_roes.bind("<Double-1>", self.mostrar_activos_roe)
        self.actualizar()

    @staticmethod
    def tabla(panel, columnas, altura):
        marco = ttk.Frame(panel)
        marco.pack(fill="both", expand=True)
        tabla = ttk.Treeview(marco, columns=columnas, show="headings", height=altura, selectmode="browse")
        barra = ttk.Scrollbar(marco, command=tabla.yview)
        tabla.configure(yscrollcommand=barra.set)
        for columna in columnas:
            tabla.heading(columna, text=columna)
            tabla.column(columna, width=115)
        barra.pack(side="right", fill="y")
        tabla.pack(side="left", fill="both", expand=True)
        return tabla

    @staticmethod
    def boton(panel, texto, accion):
        ttk.Button(panel, text=texto, command=accion).pack(side="left", padx=(0, 5))

    def ejecutar(self, funcion, *argumentos):
        try:
            return funcion(self.actor, *argumentos)
        except db.ErrorGestion as error:
            messagebox.showerror("Inventario", str(error), parent=self.ventana)
        except pymysql.MySQLError as error:
            db.registrar_incidente("inventario", self.actor, None, error)
            messagebox.showerror("Inventario", "No se completó la operación. Revisa incidentes.log.",
                                 parent=self.ventana)

    @staticmethod
    def seleccion(tabla):
        filas = tabla.selection()
        return int(filas[0]) if filas else None

    def seleccionado(self, tabla, aviso):
        fila = self.seleccion(tabla)
        if fila is None:
            messagebox.showinfo("Inventario", aviso, parent=self.ventana)
        return fila

    def actualizar(self):
        filas = self.ejecutar(datos.listar_activos)
        if filas is None:
            return
        seleccion = self.seleccion(self.tabla_activos)
        self.activos = {fila[0]: fila for fila in filas}
        self.tabla_activos.delete(*self.tabla_activos.get_children())
        for identificador, codigo, nombre, _, _, responsable, criticidad, _, activo, _, resultado, ipv4 in filas:
            self.tabla_activos.insert("", "end", iid=str(identificador),
                                      values=(codigo, nombre, ipv4 or "Sin IPv4", criticidad, responsable or "Sin asignar",
                                              "Vigente" if activo else "Inactivo", datos.estado_diagnostico(resultado)))
        roes = self.ejecutar(datos.listar_roes)
        if roes is not None:
            self.tabla_roes.delete(*self.tabla_roes.get_children())
            for roe, sede, referencia, cantidad in roes:
                self.tabla_roes.insert("", "end", iid=str(roe),
                                       values=(datos.codigo_roe(roe), sede, referencia, cantidad))
        if seleccion in self.activos:
            self.tabla_activos.selection_set(str(seleccion))
        self.mostrar_activo()

    def mostrar_activo(self, _evento=None):
        activo = self.seleccion(self.tabla_activos)
        self.tabla_historial.delete(*self.tabla_historial.get_children())
        if self.busqueda_ip:
            self.buscar_autorizaciones(self.busqueda_ip)
        else:
            self.cargar_alcances(())
        if activo is None or activo not in self.activos:
            self.resumen.config(text="Selecciona un activo para consultar su alcance e historial.")
            return
        _, codigo, _, tipo, dependencia, responsable, _, referencia, vigente, _, _, _ = self.activos[activo]
        detalle = f"{tipo} · {dependencia} · Responsable: {responsable or 'Sin asignar'}"
        self.resumen.config(text=f"{detalle} · {referencia}" if referencia else detalle)
        resultado = self.ejecutar(datos.detalle_activo, activo)
        if resultado is None:
            return
        alcances, escaneos = resultado
        if not self.busqueda_ip:
            self.cargar_alcances([(*fila, codigo, vigente) for fila in alcances])
        for escaneo in escaneos:
            self.tabla_historial.insert("", "end", values=escaneo)

    def cargar_alcances(self, filas):
        self.tabla_alcance.delete(*self.tabla_alcance.get_children())
        self.alcances = {fila[0]: fila[:10] for fila in filas}
        dia = datos.hoy()
        for identificador, ip, red, roe, _, desde, hasta, _, revocado, _, codigo, vigente in filas:
            estado = ("Revocado" if revocado else "Suspendido" if not vigente else
                      "Vencido" if hasta < dia else "Programado" if desde > dia else "Vigente")
            self.tabla_alcance.insert("", "end", iid=str(identificador),
                                      values=(ip, codigo, red, roe, desde, hasta, estado))

    def buscar_autorizaciones(self, prefijo=None):
        ip = prefijo if prefijo is not None else self.filtro_ip.get().strip()
        if not ip:
            self.limpiar_busqueda_ip()
            return
        filas = self.ejecutar(datos.buscar_alcances_ip, ip)
        if filas is not None:
            self.busqueda_ip = ip
            self.cargar_alcances(filas)
            self.estado_busqueda.config(text=f"{len(filas)} autorizaciones")

    def limpiar_busqueda_ip(self):
        self.busqueda_ip = ""
        self.filtro_ip.set("")
        self.estado_busqueda.config(text="")
        self.mostrar_activo()

    def formulario_activo(self, identificador=None):
        fila = self.activos.get(identificador)
        usuarios = self.ejecutar(datos.usuarios_responsables)
        if usuarios is None:
            return
        responsables = {"(Sin usuario asignado)": None, **{nombre: uid for uid, nombre in usuarios}}
        if fila and fila[9] is not None and fila[5] not in responsables:
            responsables[fila[5]] = fila[9]
        seleccionado = fila[5] if fila and fila[9] is not None else "(Sin usuario asignado)"
        valores = (fila[2], fila[11] or "", fila[3], fila[4], seleccionado, fila[6], fila[7]) if fila else (
            "", "", datos.TIPOS[0], "", seleccionado, "Alta", ""
        )
        campos = ("Nombre", "IPv4", "Tipo", "Dependencia", "Usuario responsable",
                  "Criticidad", "DNS o URL de referencia")
        opciones = {"Tipo": datos.TIPOS, "Criticidad": datos.CRITICIDADES, "Usuario responsable": tuple(responsables)}
        dialogo = Formulario(self.ventana, "Datos del activo",
                             [(k, v, opciones.get(k)) for k, v in zip(campos, valores)],
                             activar=(bool(fila[8]) if fila else True,))
        if dialogo.result:
            nombre, ipv4, tipo, dependencia, usuario, criticidad, referencia, vigente = dialogo.result
            usuario_id = responsables[usuario]
            texto_responsable = fila[5] if fila and fila[9] is None and usuario_id is None else ""
            if usuario_id is not None and fila and usuario_id == fila[9]:
                texto_responsable = fila[5]
            self.ejecutar(datos.guardar_activo, identificador, nombre, tipo, dependencia, texto_responsable,
                          criticidad, referencia, vigente, usuario_id, ipv4)
            self.actualizar()

    def nuevo_activo(self):
        self.formulario_activo()

    def editar_activo(self):
        activo = self.seleccionado(self.tabla_activos, "Selecciona el activo que quieres editar.")
        if activo is not None:
            self.formulario_activo(activo)

    def nuevo_roe(self):
        vigentes = [fila for fila in self.activos.values() if fila[8]]
        if not vigentes:
            messagebox.showinfo("Registrar RoE", "Registra primero un activo vigente.", parent=self.ventana)
            return
        dialogo = RegistroRoE(self.ventana, vigentes)
        if dialogo.result:
            identificador = self.ejecutar(datos.registrar_roe, *dialogo.result)
            if identificador is not None:
                messagebox.showinfo("Registrar RoE", f"Se registró {datos.codigo_roe(identificador)}.",
                                    parent=self.ventana)
                self.actualizar()

    def mostrar_activos_roe(self, _evento):
        roe = self.seleccion(self.tabla_roes)
        if roe is not None:
            miembros = self.ejecutar(datos.activos_del_roe, roe)
            if miembros is not None:
                ventana = tk.Toplevel(self.ventana)
                ventana.title(f"Activos de {datos.codigo_roe(roe)}")
                ventana.geometry("620x420")
                ventana.transient(self.ventana)
                tabla = self.tabla(ventana, ("Código", "Activo"), 12)
                for fila in miembros:
                    tabla.insert("", "end", values=fila)

    def nuevo_alcance(self):
        activo = self.seleccionado(self.tabla_activos, "Selecciona el activo que quieres autorizar.")
        if activo is None:
            return
        roes = self.ejecutar(datos.listar_roes, activo)
        if roes is None:
            return
        documentos = {
            f"{datos.codigo_roe(roe)} · {sede}": roe for roe, sede, _, _ in roes
        }
        documentos["(Referencia externa)"] = None
        dia = datos.hoy().isoformat()
        campos = (("IPv4", self.activos[activo][11] or ""), ("Subred CIDR", ""),
                  ("RoE registrado", next(iter(documentos))),
                  ("Referencia externa (si aplica)", ""),
                  ("Aprobador", ""), ("Desde (AAAA-MM-DD)", dia), ("Hasta (AAAA-MM-DD)", dia),
                  ("Límites, URL o ventana del RoE", ""))
        dialogo = Formulario(self.ventana, "Autorización registrada en el RoE",
                             [(nombre, valor, tuple(documentos) if nombre == "RoE registrado" else None)
                              for nombre, valor in campos], datos.TECNICAS)
        if dialogo.result:
            ip, red, documento, referencia, aprobador, desde, hasta, limites, tecnicas = dialogo.result
            self.ejecutar(datos.autorizar, activo, ip, red, referencia, aprobador, desde, hasta, limites,
                          tecnicas, documentos[documento])
            self.mostrar_activo()

    def mostrar_alcance(self):
        alcance = self.seleccionado(self.tabla_alcance, "Selecciona una autorización.")
        if alcance is not None:
            _, ip, red, roe, aprobador, desde, hasta, tecnicas, _, limites = self.alcances[alcance]
            metodos = "\n".join(tecnicas.split("|"))
            messagebox.showinfo("Reglas de Compromiso",
                                f"{roe}\n{ip} · {red}\nAprobador: {aprobador}\n"
                                f"Vigencia: {desde} al {hasta}\nLímites: {limites or 'Ver RoE'}"
                                f"\n\nMétodos autorizados\n{metodos}",
                                parent=self.ventana)

    def revocar(self):
        alcance = self.seleccionado(self.tabla_alcance, "Selecciona la autorización que quieres revocar.")
        if alcance is not None and messagebox.askyesno(
            "Revocar autorización", "¿Quieres revocar este alcance? Su historial se conservará.",
            parent=self.ventana,
        ):
            self.ejecutar(datos.revocar, alcance)
            self.mostrar_activo()
