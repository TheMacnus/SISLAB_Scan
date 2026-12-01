from collections import Counter
from ipaddress import IPv4Address
import json
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import base_datos as db
import capturas
from diagnostico import ErrorDiagnostico, transaccion
from informe_red import version_servicio


def cargar_panel(actor):
    with transaccion(actor) as cursor:
        cursor.execute("""
            SELECT d.ip, ubicaciones.red, ubicaciones.mac
            FROM direcciones d
            LEFT JOIN (
                SELECT direccion_id, red, mac FROM observaciones_red
                UNION
                SELECT direccion_id, red, mac FROM escaneos
            ) ubicaciones ON ubicaciones.direccion_id = d.id
        """)
        dispositivos = sorted(cursor.fetchall(), key=lambda fila: (IPv4Address(fila[0]), fila[1] or "",
                                                                    fila[2] or ""))
        cursor.execute("""
            SELECT a.codigo, a.nombre, a.tipo, a.dependencia, a.criticidad, a.activo,
                   COUNT(v.escaneo_id)
            FROM activos a
            LEFT JOIN alcances_activo r ON r.activo_id = a.id
            LEFT JOIN escaneos_activo v ON v.alcance_id = r.id
            GROUP BY a.id, a.codigo, a.nombre, a.tipo, a.dependencia, a.criticidad, a.activo
            ORDER BY a.codigo
        """)
        activos = cursor.fetchall()
        cursor.execute("""
            SELECT e.id, d.ip, e.red, a.codigo, e.iniciado_en, e.resultado,
                   (SELECT COUNT(*) FROM puertos_escaneados p
                    WHERE p.escaneo_id = e.id AND p.estado = 'open') AS abiertos
            FROM escaneos e
            JOIN direcciones d ON d.id = e.direccion_id
            LEFT JOIN escaneos_activo v ON v.escaneo_id = e.id
            LEFT JOIN alcances_activo r ON r.id = v.alcance_id
            LEFT JOIN activos a ON a.id = r.activo_id
            ORDER BY e.id DESC
        """)
        diagnosticos = cursor.fetchall()
        cursor.execute("""
            SELECT d.ip, e.red, p.puerto, p.protocolo, p.servicio, p.detalles, e.id, e.iniciado_en
            FROM (
                SELECT x.id AS escaneo, ROW_NUMBER() OVER (
                    PARTITION BY x.direccion_id, x.red ORDER BY x.iniciado_en DESC, x.id DESC
                ) AS orden
                FROM escaneos x
                WHERE EXISTS (
                    SELECT 1 FROM etapas_escaneo t
                    WHERE t.escaneo_id = x.id AND t.etapa IN ('TCP','TCP SYN','UDP','Importado')
                      AND t.resultado = 'Respondió'
                ) OR (
                    NOT EXISTS (SELECT 1 FROM etapas_escaneo t WHERE t.escaneo_id = x.id)
                    AND x.resultado IN ('Completado','Respondió')
                )
            ) ultimos
            JOIN escaneos e ON e.id = ultimos.escaneo
            JOIN direcciones d ON d.id = e.direccion_id
            JOIN puertos_escaneados p ON p.escaneo_id = e.id AND p.estado = 'open'
            WHERE ultimos.orden = 1
            ORDER BY INET_ATON(d.ip), e.red, p.protocolo, p.puerto
        """)
        puertos = cursor.fetchall()
        cursor.execute(
            "SELECT id, archivo, importado_en, paquetes, bytes_trafico, resumen "
            "FROM capturas_wireshark ORDER BY id DESC"
        )
        capturas_guardadas = cursor.fetchall()
    return dispositivos, activos, diagnosticos, puertos, capturas_guardadas


class PanelRed:
    def __init__(self, app, actor):
        self.app = app
        self.actor = actor
        self.datos_tablas = ()
        self.resumenes_capturas = {}
        self.ventana = tk.Toplevel(app.ventana)
        self.ventana.title("Panel de diagnóstico de red")
        self.ventana.geometry("1080x690")
        self.ventana.minsize(780, 500)
        self.ventana.transient(app.ventana)
        self.ventana.grab_set()
        self.ventana.protocol("WM_DELETE_WINDOW", self.cerrar)

        panel = ttk.Frame(self.ventana, padding=20)
        panel.pack(fill="both", expand=True)
        cabecera = ttk.Frame(panel)
        cabecera.pack(fill="x")
        ttk.Label(cabecera, text="Panel de diagnóstico", style="Titulo.TLabel").pack(side="left")
        self.actualizar_boton = ttk.Button(cabecera, text="Actualizar", command=self.actualizar)
        self.actualizar_boton.pack(side="right")
        ttk.Button(cabecera, text="Cerrar", command=self.cerrar).pack(side="right", padx=8)

        resumen = ttk.Frame(panel)
        resumen.pack(fill="x", pady=(16, 10))
        self.contadores = []
        for columna, titulo in enumerate(("IP y subred", "Activos vigentes", "Diagnósticos", "Puertos abiertos")):
            resumen.columnconfigure(columna, weight=1, uniform="contadores")
            tarjeta = tk.Frame(resumen, bg="#eaf3fa", padx=12, pady=8)
            tarjeta.grid(row=0, column=columna, sticky="ew", padx=(0, 8))
            valor = tk.Label(tarjeta, text="—", font=("Segoe UI", 21, "bold"), bg="#eaf3fa", fg="#175b79")
            valor.pack(anchor="w")
            tk.Label(tarjeta, text=titulo, bg="#eaf3fa", fg="#172c42").pack(anchor="w")
            self.contadores.append(valor)

        barra = ttk.Frame(panel)
        barra.pack(fill="x", pady=(4, 8))
        self.estado = ttk.Label(barra, text="")
        self.estado.pack(side="left")
        self.filtro = tk.StringVar(master=barra)
        ttk.Entry(barra, textvariable=self.filtro, width=24).pack(side="right")
        ttk.Label(barra, text="Filtrar filas").pack(side="right", padx=8)
        self.filtro.trace_add("write", self.aplicar_filtro)

        pestanas = ttk.Notebook(panel)
        pestanas.pack(fill="both", expand=True)
        self.pestanas = pestanas
        self.tablas = [
            self.tabla(pestanas, "Dispositivos", ("IPv4", "Subred", "MAC")),
            self.tabla(pestanas, "Inventario", ("Código", "Activo", "Tipo", "Dependencia",
                                               "Criticidad", "Estado", "Diagnósticos")),
            self.tabla(pestanas, "Diagnósticos", ("Escaneo", "IPv4", "Subred", "Activo",
                                                 "Inicio UTC", "Resultado", "Puertos abiertos")),
            self.tabla(pestanas, "Puertos abiertos", ("IPv4", "Subred", "Puerto", "Protocolo",
                                                    "Servicio", "Producto y versión", "Escaneo", "Inicio UTC"),
                       "Puertos confirmados en el diagnóstico más reciente con respuesta por IP y subred. "
                       "Incluye informes importados y muestra la fecha de la medición."),
            self.tabla(pestanas, "Wireshark", ("Captura", "Archivo", "Importación", "Paquetes",
                                              "Bytes", "HTTP, FTP o Telnet"),
                       "Importa un archivo PCAP, PCAPNG o CAP para consultar el resumen de tráfico."),
        ]
        pagina_capturas = pestanas.nametowidget(pestanas.tabs()[-1])
        barra_capturas = ttk.Frame(pagina_capturas)
        barra_capturas.pack(fill="x", pady=(8, 0))
        self.importar_boton = ttk.Button(barra_capturas, text="Importar captura",
                                        command=self.importar_captura)
        self.importar_boton.pack(side="left")
        ttk.Button(barra_capturas, text="Ver resumen", command=self.ver_captura).pack(side="left", padx=8)
        for tabla in self.tablas[:2]:
            tabla.bind("<Double-1>", lambda evento: self.abrir_diagnosticos(evento.widget))
        self.actualizar()

    @staticmethod
    def tabla(pestanas, titulo, columnas, nota=""):
        panel = ttk.Frame(pestanas, padding=8)
        pestanas.add(panel, text=titulo)
        if nota:
            ttk.Label(panel, text=nota, wraplength=720).pack(anchor="w", pady=(0, 8))
        marco = ttk.Frame(panel)
        marco.pack(fill="both", expand=True)
        marco.rowconfigure(0, weight=1)
        marco.columnconfigure(0, weight=1)
        tabla = ttk.Treeview(marco, columns=columnas, show="headings")
        vertical = ttk.Scrollbar(marco, command=tabla.yview)
        horizontal = ttk.Scrollbar(marco, orient="horizontal", command=tabla.xview)
        tabla.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
        for columna in columnas:
            tabla.heading(columna, text=columna)
            tabla.column(columna, width=180 if columna == "Producto y versión" else 122, minwidth=95)
        tabla.grid(row=0, column=0, sticky="nsew")
        vertical.grid(row=0, column=1, sticky="ns")
        horizontal.grid(row=1, column=0, sticky="ew")
        return tabla

    def actualizar(self):
        if self.app.ocupado:
            return
        self.actualizar_boton.state(["disabled"])
        self.estado.config(text="Consultando MariaDB…")
        self.app.en_segundo_plano(cargar_panel, self.mostrar, self.error, self.actor)

    def mostrar(self, datos):
        dispositivos, activos, diagnosticos, puertos, capturas_guardadas = datos
        self.resumenes_capturas = {
            identificador: json.loads(resumen)
            for identificador, _, _, _, _, resumen in capturas_guardadas
        }
        conteos = Counter((ip, red) for ip, red, _ in dispositivos)
        # Una fila sin MAC puede coexistir con otra que sí la identificó.
        dispositivos = [(ip, red or "Sin subred", mac or "Sin MAC") for ip, red, mac in dispositivos
                        if mac or conteos[ip, red] == 1]
        activos_vigentes = sum(bool(fila[5]) for fila in activos)
        for etiqueta, valor in zip(
            self.contadores, (len(conteos), activos_vigentes, len(diagnosticos), len(puertos))
        ):
            etiqueta.config(text=str(valor))
        self.datos_tablas = (
            dispositivos,
            [(*fila[:5], "Vigente" if fila[5] else "Inactivo", fila[6]) for fila in activos],
            [(*fila[:3], fila[3] or "Sin vínculo", *fila[4:]) for fila in diagnosticos],
            [(ip, red, puerto, protocolo.upper(), servicio or "Sin identificar", version_servicio(detalle),
              escaneo, fecha) for ip, red, puerto, protocolo, servicio, detalle, escaneo, fecha in puertos],
            [(identificador, archivo, fecha, paquetes, bytes_trafico,
              ", ".join(sorted(self.resumenes_capturas[identificador]["texto_claro"])) or "Sin detección")
             for identificador, archivo, fecha, paquetes, bytes_trafico, _ in capturas_guardadas],
        )
        self.aplicar_filtro()
        self.actualizar_boton.state(["!disabled"])
        self.estado.config(text="Datos actualizados.")

    def aplicar_filtro(self, *_):
        filtro = self.filtro.get().strip().casefold()
        for tabla, filas in zip(self.tablas, self.datos_tablas):
            tabla.delete(*tabla.get_children())
            for fila in filas:
                if not filtro or any(filtro in str(celda).casefold() for celda in fila):
                    tabla.insert("", "end", values=fila)

    def abrir_diagnosticos(self, tabla):
        seleccion = tabla.selection()
        if seleccion:
            clave = tabla.item(seleccion[0], "values")[0]
            self.filtro.set(clave)
            self.pestanas.select(2)

    def error(self, error):
        db.registrar_incidente("panel_diagnostico", self.actor, None, error)
        mensaje = (str(error) if isinstance(error, ErrorDiagnostico) else
                   "No se pudo completar la operación. Revisa incidentes.log.")
        self.estado.config(text=mensaje)
        self.actualizar_boton.state(["!disabled"])

    def importar_captura(self):
        if self.app.ocupado:
            return
        archivo = filedialog.askopenfilename(
            parent=self.ventana, title="Seleccionar captura de Wireshark",
            filetypes=[("Archivos de captura", "*.pcap *.pcapng *.cap")],
        )
        if archivo:
            self.estado.config(text="Analizando la captura con TShark…")
            self.app.en_segundo_plano(capturas.importar, lambda _: self.actualizar(),
                                        self.error, self.actor, archivo)

    def ver_captura(self):
        tabla = self.tablas[-1]
        seleccion = tabla.selection()
        if not seleccion:
            self.estado.config(text="Selecciona una captura para consultar el resumen.")
            return
        identificador = int(tabla.item(seleccion[0], "values")[0])
        resumen = self.resumenes_capturas[identificador]
        protocolos = ", ".join(f"{nombre}: {n}" for nombre, n in resumen["protocolos"].items())
        ips = "\n".join(f"{ip} · {n} paquetes" for ip, n in resumen["ips"])
        claro = ", ".join(f"{nombre.upper()}: {n}" for nombre, n in resumen["texto_claro"].items())
        messagebox.showinfo(
            "Resumen de captura",
            f"Capas y protocolos observados\n{protocolos or 'Sin datos'}\n\n"
            f"Indicadores de tráfico en texto claro\n{claro or 'Sin detección'}\n\n"
            f"IP más frecuentes en la captura\n{ips or 'Sin datos'}",
            parent=self.ventana,
        )

    def cerrar(self):
        if not self.app.ocupado:
            self.ventana.destroy()
