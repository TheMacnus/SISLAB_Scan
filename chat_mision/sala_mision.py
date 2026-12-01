import math
import time
import tkinter as tk
from tkinter import ttk


class SalaMision(tk.Toplevel):
    def __init__(self, app):
        super().__init__(app.root, bg="#0F172A")
        self.app = app
        self.withdraw()
        self.title("Recuperar la señal")
        self.geometry("650x670")
        self.minsize(500, 600)
        self.protocol("WM_DELETE_WINDOW", self.withdraw)
        self.ronda = None
        self.limite = 0
        self.etiqueta("CENTRO DE COMUNICACIONES", "#67E8F9", 10)
        self.etiqueta("Recuperar la señal", "#F8FAFC", 24)
        self.estado = self.etiqueta("", "#67E8F9", 12)
        self.reloj = ttk.Progressbar(self, maximum=45)
        self.reloj.pack(fill="x", padx=24, pady=6)
        self.pregunta = self.etiqueta("", "#F8FAFC", 13)
        self.pista = self.etiqueta("", "#FDE68A", 11)
        self.resumen = self.etiqueta("", "#A7F3D0", 11)
        self.botones = tk.Frame(self, bg="#0F172A")
        self.botones.pack(fill="x", padx=24, pady=8)
        if not app.es_admin:
            self.etiqueta("Canal privado del equipo", "#67E8F9", 11)
            self.chat = tk.Text(self, height=5, wrap="word", state="disabled",
                                bg="#1E293B", fg="#F8FAFC", relief="flat")
            self.chat.pack(fill="both", expand=True, padx=24, pady=4)
            self.entrada = ttk.Entry(self)
            self.entrada.pack(fill="x", padx=24, pady=(4, 10))
            self.entrada.bind("<Return>", self.enviar)
        self.actualizar_reloj()

    def etiqueta(self, texto, color, tamano):
        etiqueta = tk.Label(self, text=texto, bg="#0F172A", fg=color,
                            font=("Segoe UI", tamano, "bold"), wraplength=450, justify="center")
        etiqueta.pack(fill="x", padx=24, pady=3)
        return etiqueta

    def mostrar(self):
        self.deiconify()
        self.lift()
        self.app.enviar_cmd("@MISION_VER")

    def actualizar(self, datos):
        nueva = self.ronda != datos["id"]
        self.ronda = datos["id"]
        fase = datos["fase"]
        abierta = fase == "abierta"
        self.limite = time.monotonic() + datos["restante"] if abierta else 0
        equipo = datos["equipo"] or ("Vista del moderador" if self.app.es_admin else "")
        self.estado.config(text=f"{equipo}   ·   {datos['total']} votos registrados" if equipo else "")
        self.pregunta.config(text=datos["pregunta"] or "Esperando el inicio de la misión")
        self.pista.config(text=f"Pista reservada · {datos['pista']}" if datos["pista"] else "")
        self.resumen.config(text=datos["resumen"])
        for boton in self.botones.winfo_children():
            boton.destroy()
        if self.app.es_admin:
            if fase in {"espera", "fin"}:
                self.boton("Iniciar misión", "@MISION_INICIAR")
            elif fase == "pausa":
                self.boton("Abrir segunda ronda", "@MISION_SIGUIENTE")
        else:
            if nueva:
                self.chat.config(state="normal")
                self.chat.delete("1.0", "end")
                self.chat.config(state="disabled")
            self.entrada.config(state="normal" if fase in {"abierta", "pausa"} else "disabled")
            if abierta:
                for i, opcion in enumerate(datos["opciones"]):
                    voto = datos["voto"]
                    titulo = f"✓ {opcion}" if voto == i else opcion
                    boton = self.boton(titulo, "@MISION_VOTAR", f"{self.ronda},{i}")
                    if voto is not None:
                        boton.state(["disabled"])
        if nueva and abierta and self.state() == "withdrawn":
            self.deiconify()

    def boton(self, texto, comando, argumento=""):
        boton = ttk.Button(self.botones, text=texto,
                           command=lambda: self.app.enviar_cmd(comando, argumento))
        boton.pack(fill="x", pady=2)
        return boton

    def actualizar_reloj(self):
        segundos = max(0, math.ceil(self.limite - time.monotonic()))
        self.reloj.configure(value=segundos)
        titulo = f"Recuperar la señal · {segundos} s" if self.limite else "Recuperar la señal"
        self.title(titulo)
        self.after(200, self.actualizar_reloj)

    def enviar(self, _evento):
        texto = self.entrada.get().strip()
        if texto:
            self.app.enviar_cmd("@MISION_CHAT", texto)
            self.entrada.delete(0, "end")

    def mensaje(self, datos):
        if datos["id"] != self.ronda or datos["nombre"] in self.app.bloqueados:
            return
        self.chat.config(state="normal")
        self.chat.insert("end", f"{datos['nombre']}: {datos['texto']}\n")
        self.chat.see("end")
        self.chat.config(state="disabled")
