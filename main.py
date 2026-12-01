import logging
from concurrent.futures import ThreadPoolExecutor
import tkinter as tk
from tkinter import ttk

import pymysql

import base_datos
from diagnostico_ui import Diagnostico
from gestion_ui import GestionUsuarios
from hallazgos_ui import Auditoria, Hallazgos
from inventario_ui import Inventario
from panel_red import PanelRed


class Aplicacion:
    def __init__(self, ventana):
        self.ventana = ventana
        self.trabajador = ThreadPoolExecutor(max_workers=1)
        self.ocupado = False
        self.accion = None
        self.ventana.title("Diagnóstico de vulnerabilidades")
        self.ventana.configure(bg="#eef2f7")
        self.ventana.geometry("540x580")
        self.ventana.minsize(460, 570)
        self.ventana.protocol("WM_DELETE_WINDOW", self.cerrar)
        self.ventana.bind("<Return>", lambda _evento: self.ejecutar_accion())

        estilo = ttk.Style(ventana)
        estilo.theme_use("clam")
        estilo.configure("TFrame", background="white")
        estilo.configure("TLabel", background="white", foreground="#172c42",
                         font=("Segoe UI", 11))
        estilo.configure("Titulo.TLabel", font=("Segoe UI", 22, "bold"))
        estilo.configure("Proyecto.TLabel", foreground="#245d79",
                         font=("Segoe UI", 11, "bold"))
        estilo.configure("TEntry", padding=8)
        estilo.configure("TButton", padding=10, font=("Segoe UI", 11, "bold"),
                         background="#175b79", foreground="white", borderwidth=0)
        estilo.map("TButton", background=[("disabled", "#596773"), ("active", "#124760")])

        self.panel = ttk.Frame(ventana, padding=(30, 24))
        self.panel.pack(fill="both", expand=True, padx=28, pady=28)
        self.preparar_base()

    def encabezado(self, titulo, detalle):
        for control in self.panel.winfo_children():
            control.destroy()
        self.accion = None
        ttk.Label(self.panel, text="Diagnóstico de vulnerabilidades",
                  style="Proyecto.TLabel").pack(anchor="w")
        ttk.Label(self.panel, text=titulo, style="Titulo.TLabel").pack(
            anchor="w", pady=(8, 4)
        )
        ttk.Label(self.panel, text=detalle, wraplength=340).pack(anchor="w", pady=(0, 15))

    def boton(self, texto, accion):
        self.accion = accion
        control = ttk.Button(self.panel, text=texto, command=self.ejecutar_accion)
        control.pack(fill="x", pady=(12, 0))
        return control

    def ejecutar_accion(self):
        if not self.ocupado and self.accion is not None:
            self.accion()

    def en_segundo_plano(self, tarea, al_completar, al_fallar, *argumentos):
        self.ocupado = True
        futuro = self.trabajador.submit(tarea, *argumentos)

        def revisar():
            if not futuro.done():
                self.ventana.after(50, revisar)
                return
            self.ocupado = False
            try:
                resultado = futuro.result()
            except (pymysql.MySQLError, ValueError, RuntimeError) as error:
                al_fallar(error)
            else:
                al_completar(resultado)

        self.ventana.after(50, revisar)

    def preparar_base(self):
        self.encabezado("Conectando con XAMPP", "Verificando la base de datos y sus tablas…")
        self.en_segundo_plano(base_datos.inicializar, self.mostrar_formulario,
                              self.mostrar_error_base)

    def mostrar_error_base(self, error):
        base_datos.registrar_incidente("acceso", None, None, error)
        logging.error("Error de base de datos (%s, código %s)",
                      type(error).__name__, self.codigo_error(error))
        codigo = self.codigo_error(error)
        if codigo in (2002, 2003, 2006, 2013):
            detalle = "Inicia MySQL en el panel de XAMPP y vuelve a intentar."
        elif codigo in (1044, 1045, 1142):
            detalle = "Revisa las credenciales y los permisos de MySQL."
        else:
            detalle = "Revisa la configuración de MySQL y el esquema diagnostico_vuln."
        self.encabezado("Error de conexión", detalle)
        self.boton("Reintentar", self.preparar_base)

    @staticmethod
    def codigo_error(error):
        if error.args and isinstance(error.args[0], int):
            return error.args[0]
        return None

    def campo(self, titulo, mostrar=""):
        ttk.Label(self.panel, text=titulo).pack(anchor="w")
        entrada = ttk.Entry(self.panel, show=mostrar)
        entrada.pack(fill="x", pady=(4, 9))
        return entrada

    def mostrar_formulario(self, existe, mensaje=""):
        if not existe:
            self.encabezado("Configuración inicial",
                            "En la consola privada del servidor, ejecuta iniciar.cmd --crear-admin.")
            self.boton("Reintentar", self.preparar_base)
            return
        self.encabezado("Iniciar sesión", "Ingresa tus credenciales.")
        self.usuario = self.campo("Usuario")
        self.clave = self.campo("Contraseña", "*")
        self.enviar = self.boton("Ingresar", self.enviar_formulario)
        self.mensaje = ttk.Label(self.panel, text=mensaje, wraplength=340)
        self.mensaje.pack(anchor="w", pady=(8, 0))
        self.usuario.focus_set()

    def enviar_formulario(self):
        usuario = self.usuario.get().strip()
        clave = self.clave.get()
        if not usuario or len(usuario) > 64 or not clave or len(clave) > 256:
            self.mensaje.config(text="Escribe un usuario de hasta 64 caracteres y una contraseña de hasta 256.")
            return
        self.mensaje.config(text="Verificando…")
        self.enviar.state(["disabled"])
        self.clave.delete(0, tk.END)
        self.en_segundo_plano(base_datos.autenticar, self.mostrar_sesion,
                              self.mostrar_error_base, usuario, clave)

    def mostrar_sesion(self, cuenta):
        if cuenta is None:
            self.enviar.state(["!disabled"])
            self.mensaje.config(text="Usuario o contraseña incorrectos.")
            self.clave.focus_set()
            return
        actor, usuario, rol = cuenta
        self.encabezado("Sesión iniciada", f"Bienvenido, {usuario}.")
        ttk.Button(self.panel, text="Panel de diagnóstico",
                   command=lambda: PanelRed(self, actor)).pack(fill="x", pady=(12, 0))
        ttk.Button(self.panel, text="Inventario y alcance autorizado",
                   command=lambda: Inventario(self.ventana, actor, rol == base_datos.ADMINISTRADOR)
                   ).pack(fill="x", pady=(12, 0))
        ttk.Button(self.panel, text="Diagnóstico de red",
                   command=lambda: Diagnostico(self, actor, rol == base_datos.ADMINISTRADOR)
                   ).pack(fill="x", pady=(12, 0))
        if rol == base_datos.ADMINISTRADOR:
            ttk.Button(self.panel, text="Auditoría de actividad",
                       command=lambda: Auditoria(self, actor)).pack(fill="x", pady=(12, 0))
            ttk.Button(
                self.panel, text="Gestionar usuarios y roles",
                command=lambda: GestionUsuarios(self.ventana, actor, self.fin_gestion),
            ).pack(fill="x", pady=(12, 0))
        ttk.Button(self.panel, text="Hallazgos de vulnerabilidades",
                   command=lambda: Hallazgos(self, actor)).pack(fill="x", pady=(12, 0))
        self.boton("Cerrar sesión", lambda: self.cerrar_sesion(actor))

    def cerrar_sesion(self, actor):
        try:
            base_datos.registrar_evento(actor, "cerrar_sesion", actor, "Cierre desde el menú")
        except pymysql.MySQLError as error:
            base_datos.registrar_incidente("cerrar_sesion", actor, None, error)
        self.mostrar_formulario(True)

    def fin_gestion(self, acceso_revocado):
        if acceso_revocado:
            self.mostrar_formulario(True, "Tu acceso administrativo cambió. Ingresa de nuevo.")

    def cerrar(self):
        self.trabajador.shutdown(wait=False, cancel_futures=True)
        self.ventana.destroy()


if __name__ == "__main__":
    ventana = tk.Tk()
    Aplicacion(ventana)
    ventana.mainloop()
