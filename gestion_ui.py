import tkinter as tk
from tkinter import messagebox, simpledialog, ttk

import pymysql

import base_datos as db


class DatosUsuario(simpledialog.Dialog):
    def __init__(self, ventana, roles, actual=None):
        self.roles = dict(roles)
        self.actual = actual
        super().__init__(ventana, "Editar usuario" if actual else "Crear usuario")

    def body(self, panel):
        self.usuario = tk.StringVar(value=self.actual[1] if self.actual else "")
        self.clave = tk.StringVar()
        self.activo = tk.BooleanVar(value=bool(self.actual[4]) if self.actual else True)
        ttk.Label(panel, text="Usuario").grid(row=0, column=0, sticky="w", padx=8)
        entrada = ttk.Entry(panel, textvariable=self.usuario, width=30)
        entrada.grid(row=0, column=1, pady=5)
        if self.actual:
            entrada.state(["readonly"])
            ttk.Checkbutton(panel, text="Cuenta activa", variable=self.activo).grid(
                row=1, column=1, sticky="w"
            )
        else:
            ttk.Label(panel, text="Contraseña").grid(row=1, column=0, sticky="w", padx=8)
            ttk.Entry(panel, textvariable=self.clave, show="*", width=30).grid(
                row=1, column=1, pady=5
            )
        ttk.Label(panel, text="Rol").grid(row=2, column=0, sticky="w", padx=8)
        self.rol = ttk.Combobox(panel, values=list(self.roles.values()), state="readonly", width=27)
        self.rol.grid(row=2, column=1, pady=5)
        self.rol.set(self.roles[self.actual[2] if self.actual else db.OPERADOR])
        return self.rol if self.actual else entrada

    def apply(self):
        rol = next(rol_id for rol_id, nombre in self.roles.items() if nombre == self.rol.get())
        self.result = ((self.actual[0], rol, self.activo.get()) if self.actual else
                       (self.usuario.get(), self.clave.get(), rol))
        self.clave.set("")


class GestionUsuarios:
    def __init__(self, padre, actor, al_cerrar):
        self.actor = actor
        self.al_cerrar = al_cerrar
        self.usuarios = {}
        self.roles = {}
        self.ventana = tk.Toplevel(padre)
        self.ventana.title("Usuarios y roles")
        self.ventana.transient(padre)
        self.ventana.minsize(570, 430)
        self.ventana.protocol("WM_DELETE_WINDOW", self.cerrar)
        self.ventana.grab_set()

        pestanas = ttk.Notebook(self.ventana)
        pestanas.pack(fill="both", expand=True, padx=16, pady=16)
        usuarios = ttk.Frame(pestanas, padding=12)
        roles = ttk.Frame(pestanas, padding=12)
        pestanas.add(usuarios, text="Usuarios")
        pestanas.add(roles, text="Roles")
        self.tabla_usuarios = self.tabla(usuarios, ("Usuario", "Rol", "Estado"))
        self.tabla_roles = self.tabla(roles, ("Rol",))
        self.boton(usuarios, "Crear usuario", self.nuevo_usuario)
        self.boton(usuarios, "Editar rol o estado", self.editar_usuario)
        self.boton(roles, "Crear rol", self.nuevo_rol)
        self.boton(roles, "Renombrar rol", self.renombrar_rol)
        self.boton(self.ventana, "Cerrar", self.cerrar)
        self.actualizar_listas()

    @staticmethod
    def tabla(panel, columnas):
        marco = ttk.Frame(panel)
        marco.pack(fill="both", expand=True, pady=(0, 12))
        tabla = ttk.Treeview(marco, columns=columnas, show="headings", selectmode="browse")
        barra = ttk.Scrollbar(marco, orient="vertical", command=tabla.yview)
        tabla.configure(yscrollcommand=barra.set)
        for columna in columnas:
            tabla.heading(columna, text=columna)
            tabla.column(columna, width=155)
        barra.pack(side="right", fill="y")
        tabla.pack(side="left", fill="both", expand=True)
        return tabla

    @staticmethod
    def boton(panel, texto, accion):
        ttk.Button(panel, text=texto, command=accion).pack(side="left", padx=(8, 0), pady=(0, 8))

    def cerrar(self, revocado=False):
        self.ventana.destroy()
        self.al_cerrar(revocado)

    def actualizar_listas(self):
        try:
            usuarios, roles = db.listar_gestion(self.actor)
        except db.ErrorGestion as error:
            messagebox.showerror("Acceso administrativo", str(error), parent=self.ventana)
            self.cerrar(True)
            return
        except (pymysql.MySQLError, ValueError):
            messagebox.showerror("Error", "No se pudo cargar la gestión. Revisa incidentes.log.",
                                 parent=self.ventana)
            self.cerrar()
            return
        self.usuarios = {fila[0]: fila for fila in usuarios}
        self.roles = dict(roles)
        self.tabla_usuarios.delete(*self.tabla_usuarios.get_children())
        self.tabla_roles.delete(*self.tabla_roles.get_children())
        for identificador, usuario, _, rol, activo in usuarios:
            self.tabla_usuarios.insert("", "end", iid=str(identificador),
                                      values=(usuario, rol, "Activo" if activo else "Inactivo"))
        for identificador, nombre in roles:
            self.tabla_roles.insert("", "end", iid=str(identificador), values=(nombre,))

    def guardar(self, operacion, *argumentos):
        try:
            operacion(self.actor, *argumentos)
        except db.ErrorGestion as error:
            messagebox.showerror("Cambio rechazado", str(error), parent=self.ventana)
            return error
        except (pymysql.MySQLError, ValueError):
            messagebox.showerror("Error al guardar", "Revisa incidentes.log para identificar el incidente.",
                                 parent=self.ventana)
            return None
        self.actualizar_listas()
        return True

    def seleccionado(self, tabla, mensaje):
        seleccion = tabla.selection()
        if seleccion:
            return int(seleccion[0])
        messagebox.showinfo("Selecciona un registro", mensaje, parent=self.ventana)
        return None

    def nuevo_usuario(self):
        dialogo = DatosUsuario(self.ventana, self.roles)
        if not dialogo.result:
            return
        usuario, clave, rol = dialogo.result
        while isinstance(self.guardar(db.crear_usuario, usuario, clave, rol), db.UsuarioDuplicado):
            usuario = simpledialog.askstring("Usuario duplicado", "Escribe otro nombre de usuario",
                                             parent=self.ventana)
            if usuario is None:
                return

    def editar_usuario(self):
        usuario_id = self.seleccionado(self.tabla_usuarios, "Selecciona el usuario que quieres editar.")
        if usuario_id is not None:
            dialogo = DatosUsuario(self.ventana, self.roles, self.usuarios[usuario_id])
            if dialogo.result:
                self.guardar(db.actualizar_usuario, *dialogo.result)

    def nuevo_rol(self):
        nombre = simpledialog.askstring("Crear rol", "Nombre del rol", parent=self.ventana)
        if nombre is not None:
            self.guardar(db.guardar_rol, nombre)

    def renombrar_rol(self):
        rol_id = self.seleccionado(self.tabla_roles, "Selecciona el rol que quieres renombrar.")
        if rol_id is not None:
            nombre = simpledialog.askstring("Renombrar rol", "Nombre del rol", parent=self.ventana,
                                           initialvalue=self.roles[rol_id])
            if nombre is not None:
                self.guardar(db.guardar_rol, nombre, rol_id)
