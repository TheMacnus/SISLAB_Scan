import socket, threading, queue, re, json, time, math, itertools, csv
from datetime import datetime
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from sala_mision import SalaMision

HOST, PORT = "127.0.0.1", 8000     # cambia HOST por la IP del servidor si es otro PC

# ---------- Paleta corporativa ----------
BG, PANEL, BORDE = "#F3F4F6", "#FFFFFF", "#E5E7EB"
SIDE, SIDE_2, SIDE_H = "#1E293B", "#334155", "#2A3A52"
AZUL, AZUL_H = "#2563EB", "#1D4ED8"
TEXTO, TEXTO_2 = "#111827", "#6B7280"
SIDE_TXT, SIDE_TXT_2 = "#E2E8F0", "#94A3B8"
VERDE, AMBAR, ROJO, GRIS, BLANCO = "#22C55E", "#F59E0B", "#EF4444", "#CBD5E1", "#FFFFFF"
FUENTE = ("Segoe UI", 10)
FUENTE_B = ("Segoe UI", 10, "bold")
FUENTE_S = ("Segoe UI", 9)
FUENTE_T = ("Segoe UI", 13, "bold")
COLORES = ["#1D4ED8", "#047857", "#B45309", "#7C3AED", "#BE123C", "#0E7490", "#4B5563"]
ESTADOS = {"Disponible": VERDE, "Ocupado": ROJO, "Ausente": AMBAR}

# ---------- Género y métricas ----------
GRUPOS = ("H", "M", "N")                                              # Hombre, Mujer, No indicado
NOM_G = {"H": "Hombres", "M": "Mujeres", "N": "Sin indicar"}
COL_G = {"H": "#2563EB", "M": "#DB2777", "N": "#64748B", "T": "#0F766E"}   # gráficas del panel de métricas
COL_G_CLARO = {"H": "#93C5FD", "M": "#F9A8D4", "N": "#CBD5E1"}              # barras de respuestas (llevan texto encima)

# Índice de interés (0-100) = participación + rapidez + diálogo. Cambia los pesos a tu gusto (deben sumar 1).
PESO_PART, PESO_RAPIDEZ, PESO_DIALOGO = 0.4, 0.2, 0.4
TOPE_MSGS = 3          # mensajes por persona que equivalen a "diálogo máximo"

ANCHO_OP, ALTO_OP, SEP_OP = 340, 52, 8     # tamaño de cada respuesta de la trivia
DRAWER_W = 380                             # ancho del panel lateral deslizable
ROW_H = 34                                 # alto de cada fila del equipo
FRAME = 12                                 # ms entre cuadros de animación (~80 fps)

ESTADOS_OP = {                             # fondo, borde, texto, círculo de la letra
    "normal":     ("#F8FAFC", BORDE, TEXTO, AZUL),
    "hover":      ("#EFF6FF", AZUL, TEXTO, AZUL),
    "elegida":    ("#DBEAFE", AZUL, TEXTO, AZUL),
    "correcta":   ("#DCFCE7", VERDE, TEXTO, VERDE),
    "incorrecta": ("#FEE2E2", ROJO, TEXTO, ROJO),
    "muda":       ("#F8FAFC", BORDE, "#9CA3AF", GRIS),
}


# =====================================================================
#  Motor de animaciones (basado en tiempo real, así se ve fluido siempre)
# =====================================================================
def a_rgb(c):
    c = c.lstrip("#")
    return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))


def mezclar(c1, c2, t):
    a, b = a_rgb(c1), a_rgb(c2)
    return "#%02x%02x%02x" % tuple(round(x + (y - x) * t) for x, y in zip(a, b))


def lineal(t): return t
def suave(t): return 1 - (1 - t) ** 3                  # frena al final (entradas)
def suave_io(t): return t * t * (3 - 2 * t)            # acelera y frena (cambios de página)


def cancelar(w, clave):
    anims = w.__dict__.get("_anims")
    if anims and clave in anims:
        try:
            w.after_cancel(anims.pop(clave))
        except tk.TclError:
            pass


def animar(w, dur, fn, fin=None, ease=suave, clave=None, retraso=0):
    """Llama fn(progreso 0..1) cada FRAME ms durante dur ms. Una animación con la misma clave reemplaza a la anterior."""
    if clave is not None:
        cancelar(w, clave)
        anims = w.__dict__.setdefault("_anims", {})
    t0 = [0.0]

    def tick():
        try:
            t = 1.0 if dur <= 0 else min(1.0, (time.perf_counter() - t0[0]) * 1000.0 / dur)
            fn(ease(t))
            if t < 1.0:
                i = w.after(FRAME, tick)
                if clave is not None:
                    anims[clave] = i
            else:
                if clave is not None:
                    anims.pop(clave, None)
                if fin:
                    fin()
        except tk.TclError:
            pass                                       # el widget ya no existe

    def inicio():
        t0[0] = time.perf_counter()
        tick()

    try:
        i = w.after(max(1, int(retraso)), inicio)
    except tk.TclError:
        return
    if clave is not None:
        anims[clave] = i


def deslizar(w, x1, dur=380, retraso=0, ease=suave, fin=None):
    x0 = w.__dict__.get("_x", 0)

    def paso(t):
        w._x = x0 + (x1 - x0) * t
        w.place_configure(x=round(w._x))
    animar(w, dur, paso, fin=fin, ease=ease, clave="x", retraso=retraso)


def mover_y(w, y1, dur=300, retraso=0, ease=suave_io, fin=None):
    y0 = w.__dict__.get("_y", 0)

    def paso(t):
        w._y = y0 + (y1 - y0) * t
        w.place_configure(y=round(w._y))
    animar(w, dur, paso, fin=fin, ease=ease, clave="y", retraso=retraso)


def destruir(w):
    """Cancela las animaciones pendientes del widget y de sus hijos antes de destruirlo (evita errores de Tcl)."""
    try:
        for h in list(w.winfo_children()):
            destruir(h)
        for k in list(w.__dict__.get("_anims", {})):
            cancelar(w, k)
        w.destroy()
    except tk.TclError:
        pass


def color_de(n):                   # cada usuario siempre tiene el mismo color
    return COLORES[sum(map(ord, n)) % len(COLORES)]


def iniciales(n):
    mayus = [c for c in n[1:] if c.isupper()]
    return (n[0] + (mayus[0] if mayus else n[1:2])).upper()


def crear_entry(padre, **kw):
    return tk.Entry(padre, font=FUENTE, relief="flat", bg=PANEL, fg=TEXTO, insertbackground=TEXTO,
                    highlightthickness=1, highlightbackground=BORDE, highlightcolor=AZUL, **kw)


# =====================================================================
#  Cálculo de métricas (el servidor envía datos crudos; aquí se derivan)
# =====================================================================
def derivar(g, t=None):
    """Métricas de un grupo (g = datos crudos) en una pregunta de t segundos.
    part = % que respondió · acierto = % de aciertos entre quienes respondieron · tiempo = segundos promedio
    msgs = mensajes por persona · palabras = palabras por mensaje · indice = índice de interés (0-100)."""
    tot, rsp, msgs = g["total"], g["resp"], g["msgs"]
    d = {"part": 100.0 * rsp / tot if tot else 0.0,
         "acierto": 100.0 * g["ok"] / rsp if rsp else 0.0,
         "tiempo": g["tsum"] / rsp if rsp else 0.0,
         "msgs": msgs / tot if tot else 0.0,
         "palabras": g["words"] / msgs if msgs else 0.0,
         "indice": None}
    if t and tot:
        rapidez = max(0.0, 1 - d["tiempo"] / t) if rsp else 0.0
        dialogo = min(1.0, d["msgs"] / TOPE_MSGS)
        d["indice"] = 100.0 * (PESO_PART * d["part"] / 100 + PESO_RAPIDEZ * rapidez + PESO_DIALOGO * dialogo)
    return d


def sumar_grupos(lista):
    s = {"total": 0, "resp": 0, "ok": 0, "tsum": 0.0, "msgs": 0, "words": 0, "counts": [0, 0, 0, 0]}
    for g in lista:
        for k in ("total", "resp", "ok", "tsum", "msgs", "words"):
            s[k] += g[k]
        s["counts"] = [a + b for a, b in zip(s["counts"], g["counts"])]
    return s


def grupo(tema, clave):
    """Datos crudos de una pregunta para 'H', 'M', 'N' o 'T' (todos juntos)."""
    return sumar_grupos(tema["g"].values()) if clave == "T" else tema["g"][clave]


def agregado(temas, clave):
    """Métricas de un grupo sumando todas las preguntas (el índice es el promedio de los índices por pregunta)."""
    d = derivar(sumar_grupos([grupo(t, clave) for t in temas]))
    idx = [derivar(grupo(t, clave), t["t"])["indice"] for t in temas]
    idx = [i for i in idx if i is not None]
    d["indice"] = sum(idx) / len(idx) if idx else 0.0
    return d


# =====================================================================
#  Componentes reutilizables
# =====================================================================
class Boton(tk.Label):
    """Botón plano con transición de color al pasar el mouse y al presionar."""

    def __init__(self, padre, texto, comando=None, bg=AZUL, fg=BLANCO, hover=None,
                 font=FUENTE_B, padx=16, pady=8, **kw):
        super().__init__(padre, text=texto, bg=bg, fg=fg, font=font, padx=padx, pady=pady,
                         cursor="hand2", **kw)
        self.comando, self.base, self.fg0 = comando, bg, fg
        self.hover = hover or mezclar(bg, "#000000", .14)
        self.actual, self.activo = bg, True
        self.bind("<Enter>", lambda e: self._ir(self.hover))
        self.bind("<Leave>", lambda e: self._ir(self.base))
        self.bind("<ButtonPress-1>", lambda e: self._ir(mezclar(self.hover, "#000000", .15), 60))
        self.bind("<ButtonRelease-1>", self._soltar)

    def _ir(self, destino, dur=140):
        if not self.activo:
            return
        origen = self.actual

        def paso(t):
            self.actual = mezclar(origen, destino, t)
            self.config(bg=self.actual)
        animar(self, dur, paso, clave="color")

    def _soltar(self, e):
        if not self.activo:
            return
        dentro = 0 <= e.x < self.winfo_width() and 0 <= e.y < self.winfo_height()
        self._ir(self.hover if dentro else self.base, 90)
        if dentro and self.comando:
            self.comando()

    def activar(self, si):
        self.activo = si
        cancelar(self, "color")
        if si:
            self.actual = self.base
            self.config(bg=self.base, fg=self.fg0, cursor="hand2")
        else:
            self.actual = GRIS
            self.config(bg=GRIS, fg="#94A3B8", cursor="arrow")


class Interruptor(tk.Canvas):
    """Interruptor tipo 'switch' con perilla deslizante."""

    def __init__(self, padre, bg, comando=None):
        super().__init__(padre, width=44, height=24, bg=bg, highlightthickness=0, cursor="hand2")
        self.valor, self.pos, self.comando = False, 0.0, comando
        self.pista = (self.create_oval(0, 0, 24, 24, outline=""), self.create_oval(20, 0, 44, 24, outline=""),
                      self.create_rectangle(12, 0, 32, 24, outline=""))
        self.perilla = self.create_oval(3, 3, 21, 21, fill=BLANCO, outline="")
        self.bind("<Button-1>", self.alternar)
        self._dibujar()

    def _dibujar(self):
        col = mezclar(GRIS, AZUL, self.pos)
        for i in self.pista:
            self.itemconfig(i, fill=col)
        x = 3 + 20 * self.pos
        self.coords(self.perilla, x, 3, x + 18, 21)

    def alternar(self, e=None):
        self.valor = not self.valor
        origen, destino = self.pos, 1.0 if self.valor else 0.0

        def paso(t):
            self.pos = origen + (destino - origen) * t
            self._dibujar()
        animar(self, 200, paso, clave="sw", ease=suave_io)
        if self.comando:
            self.comando(self.valor)


class Selector(tk.Frame):
    """Opciones excluyentes tipo 'chips' con transición de color (se usa para elegir el género)."""

    def __init__(self, padre, opciones, bg=PANEL, comando=None):
        super().__init__(padre, bg=bg)
        self.valor, self.chips, self.comando = None, {}, comando
        for i, (clave, texto) in enumerate(opciones):
            self.columnconfigure(i, weight=1, uniform="sel")
            lbl = tk.Label(self, text=texto, bg=BG, fg=TEXTO_2, font=FUENTE_S, pady=7, cursor="hand2",
                           highlightthickness=1, highlightbackground=BORDE)
            lbl.grid(row=0, column=i, sticky="ew", padx=(0 if i == 0 else 4, 0))
            lbl.cols = (BG, TEXTO_2)
            lbl.bind("<Button-1>", lambda e, c=clave: self.elegir(c))
            self.chips[clave] = lbl

    def elegir(self, clave):
        self.valor = clave
        for k, lbl in self.chips.items():
            destino, origen = (AZUL, BLANCO) if k == clave else (BG, TEXTO_2), lbl.cols

            def paso(t, lbl=lbl, o=origen, d=destino):
                lbl.cols = (mezclar(o[0], d[0], t), mezclar(o[1], d[1], t))
                lbl.config(bg=lbl.cols[0], fg=lbl.cols[1])
            animar(lbl, 180, paso, clave="sel")
        if self.comando:
            self.comando(clave)


class Paginas(tk.Frame):
    """Contenedor de páginas que se deslizan horizontalmente al cambiar de una a otra."""

    def __init__(self, padre, n, bg, on_mover=None):
        super().__init__(padre, bg=bg)
        self.n, self.pos, self.indice, self.on_mover = n, 0.0, 0, on_mover
        self.paginas = [tk.Frame(self, bg=bg) for _ in range(n)]
        self._colocar()

    def _colocar(self):
        for i, p in enumerate(self.paginas):
            d = i - self.pos
            if abs(d) < 1.0:
                p.place(relx=d, rely=0, relwidth=1, relheight=1)
            else:
                p.place_forget()
        if self.on_mover:
            self.on_mover(self.pos)

    def ir(self, i, dur=380):
        origen, self.indice = self.pos, i

        def paso(t):
            self.pos = origen + (i - origen) * t
            self._colocar()
        animar(self, dur, paso, ease=suave_io, clave="pag")


class Opcion(tk.Canvas):
    """Una respuesta de la trivia (A/B/C/D) con barra de resultados animada."""

    def __init__(self, padre, letra):
        super().__init__(padre, width=ANCHO_OP, height=ALTO_OP, bg=PANEL, highlightthickness=0)
        self.nombre, self.cols, self._x = "normal", list(ESTADOS_OP["normal"]), ANCHO_OP + 20
        self.rect = self.create_rectangle(1, 1, ANCHO_OP - 1, ALTO_OP - 1, fill=self.cols[0], outline=self.cols[1])
        self.barra = self.create_rectangle(1, 1, 1, ALTO_OP - 1, fill="#E2E8F0", outline="")
        self.segs = [self.create_rectangle(1, 1, 1, ALTO_OP - 1, fill=COL_G_CLARO[g], outline="") for g in GRUPOS]
        self.anchos = [0.0, 0.0, 0.0]                  # ancho actual de cada segmento (hombres, mujeres, sin indicar)
        self.badge = self.create_oval(12, 13, 38, 39, fill=self.cols[3], outline="")
        self.create_text(25, 26, text=letra, fill=BLANCO, font=FUENTE_B)
        self.txt = self.create_text(50, 26, anchor="w", text="", fill=self.cols[2], font=FUENTE, width=ANCHO_OP - 125)
        self.pct = self.create_text(ANCHO_OP - 12, 26, anchor="e", text="", fill=TEXTO_2, font=FUENTE_B)

    def _pintar(self):
        f, b, tx, bd = self.cols
        self.itemconfig(self.rect, fill=f, outline=b)
        self.itemconfig(self.txt, fill=tx)
        self.itemconfig(self.badge, fill=bd)

    def estado(self, nombre, dur=180):
        destino, origen, self.nombre = ESTADOS_OP[nombre], list(self.cols), nombre

        def paso(t):
            self.cols = [mezclar(a, b, t) for a, b in zip(origen, destino)]
            self._pintar()
        if dur:
            animar(self, dur, paso, clave="col")
        else:
            cancelar(self, "col")
            paso(1.0)

    def reiniciar(self, texto, marcada=False):
        for k in ("barra", "pct", "col"):
            cancelar(self, k)
        self.itemconfig(self.txt, text=texto)
        self.itemconfig(self.pct, text="")
        self.coords(self.barra, 1, 1, 1, ALTO_OP - 1)
        for rid in self.segs:
            self.coords(rid, 1, 1, 1, ALTO_OP - 1)
        self.anchos = [0.0, 0.0, 0.0]
        self.estado("normal", 0)
        if marcada:                                    # el admin ve cuál es la correcta
            self.cols[3] = VERDE
            self._pintar()

    def barra_a(self, frac, color, dur=600, retraso=0):
        x0, x1 = self.coords(self.barra)[2], 1 + (ANCHO_OP - 2) * frac
        self.itemconfig(self.barra, fill=color)

        def paso(t):
            self.coords(self.barra, 1, 1, x0 + (x1 - x0) * t, ALTO_OP - 1)
        animar(self, dur, paso, clave="barra", retraso=retraso)

    def segmentos_a(self, fracs, dur=600, retraso=0):
        """Barra apilada por género. fracs = fracción del ancho que ocupa cada grupo (H, M, N)."""
        destino = [(ANCHO_OP - 2) * f for f in fracs]
        origen = list(self.anchos)

        def paso(t):
            x = 1.0
            for k, rid in enumerate(self.segs):
                self.anchos[k] = origen[k] + (destino[k] - origen[k]) * t
                self.coords(rid, x, 1, x + self.anchos[k], ALTO_OP - 1)
                x += self.anchos[k]
        animar(self, dur, paso, clave="barra", retraso=retraso)

    def pct_a(self, valor, dur=700, retraso=0):
        animar(self, dur, lambda t: self.itemconfig(self.pct, text=f"{round(valor * t)}%"),
               clave="pct", retraso=retraso)


class VistaPregunta(tk.Frame):
    """Pregunta con cuenta regresiva, 4 respuestas que entran en cascada y resultados animados."""

    def __init__(self, padre, app, interactiva):
        super().__init__(padre, bg=PANEL)
        self.app, self.interactiva = app, interactiva
        self.qid, self.ok, self.respondida, self.activa = None, None, None, False
        self.cab = tk.Label(self, text="SIN PREGUNTA ACTIVA", bg=PANEL, fg=TEXTO_2, font=FUENTE_S, anchor="w")
        self.cab.pack(fill="x", padx=20, pady=(16, 6))
        self.timer = tk.Canvas(self, width=ANCHO_OP, height=6, bg=PANEL, highlightthickness=0)
        self.timer.pack(padx=20)
        self.timer.create_rectangle(0, 0, ANCHO_OP, 6, fill="#E2E8F0", outline="")
        self.t_barra = self.timer.create_rectangle(0, 0, 0, 6, fill=AZUL, outline="")
        self.pregunta = tk.Label(self, text="", bg=PANEL, fg=TEXTO, font=("Segoe UI", 12, "bold"),
                                 wraplength=ANCHO_OP, justify="left", anchor="w")
        self.pregunta.pack(fill="x", padx=20, pady=14)
        self.zona = tk.Frame(self, bg=PANEL, width=ANCHO_OP, height=4 * (ALTO_OP + SEP_OP))
        self.zona.pack(padx=20)
        if not interactiva:                                    # leyenda de la separación por género (vista del admin)
            ley = tk.Frame(self, bg=PANEL); ley.pack(fill="x", padx=20, pady=(8, 0))
            for g in GRUPOS:
                tk.Frame(ley, bg=COL_G_CLARO[g], width=12, height=12).pack(side="left")
                tk.Label(ley, text=NOM_G[g], bg=PANEL, fg=TEXTO_2, font=FUENTE_S).pack(side="left", padx=(4, 14))
        self.opciones = []
        for i in range(4):
            o = Opcion(self.zona, "ABCD"[i])
            o.place(x=o._x, y=i * (ALTO_OP + SEP_OP))
            o.bind("<Enter>", lambda e, i=i: self._entra(i))
            o.bind("<Leave>", lambda e, i=i: self._sale(i))
            o.bind("<Button-1>", lambda e, i=i: self._click(i))
            self.opciones.append(o)
        texto = "El administrador lanzará la siguiente pregunta en cualquier momento." if interactiva \
            else "Aquí verás las respuestas en vivo."
        self.msg = tk.Label(self, text=texto, bg=PANEL, fg=TEXTO_2, font=FUENTE,
                            wraplength=ANCHO_OP, justify="left", anchor="w")
        self.msg.pack(fill="x", padx=20, pady=12)

    # ---- entrada de una pregunta nueva
    def mostrar(self, d):
        self.qid, self.ok, self.respondida, self.activa = d["id"], d.get("ok"), None, True
        if any(o._x < ANCHO_OP for o in self.opciones):        # primero salen las anteriores en cascada
            for i, o in enumerate(self.opciones):
                deslizar(o, -ANCHO_OP - 20, dur=240, retraso=60 * i)
            self.after(450, self._entrar, d)
        else:
            self._entrar(d)

    def _entrar(self, d):
        if self.qid != d["id"]:
            return
        self.pregunta.config(text=d["q"])
        self.msg.config(text="Elige una respuesta antes de que se acabe el tiempo." if self.interactiva
                        else "Pregunta en curso. Esperando respuestas…", fg=TEXTO_2)
        self.timer.coords(self.t_barra, 0, 0, ANCHO_OP, 6)
        for i, o in enumerate(self.opciones):
            o.reiniciar(d["opts"][i], marcada=(not self.interactiva and i == self.ok))
            o._x = ANCHO_OP + 20
            o.place_configure(x=o._x)
            o.config(cursor="hand2" if self.interactiva else "arrow")
            deslizar(o, 0, dur=450, retraso=140 * i)
        self._cuenta(d["t"], d["n"])

    def _cuenta(self, total, n):
        def paso(t):
            r = 1 - t
            self.timer.coords(self.t_barra, 0, 0, ANCHO_OP * r, 6)
            self.timer.itemconfig(self.t_barra, fill=mezclar(AZUL, ROJO, max(0.0, min(1.0, (0.3 - r) / 0.3))))
            self.cab.config(text=f"PREGUNTA {n}  ·  {math.ceil(total * r)} s")

        def fin():
            if self.activa:
                self.msg.config(text="Tiempo agotado. Calculando resultados…")
        animar(self, total * 1000, paso, fin=fin, ease=lineal, clave="cuenta")

    # ---- interacción
    def _puede(self):
        return self.interactiva and self.activa and self.respondida is None

    def _entra(self, i):
        if self._puede() and self.opciones[i].nombre == "normal":
            self.opciones[i].estado("hover", 120)

    def _sale(self, i):
        if self.opciones[i].nombre == "hover":
            self.opciones[i].estado("normal", 120)

    def _click(self, i):
        if not self._puede():
            return
        self.respondida = i
        self.app.enviar_cmd("@RESP", str(i))
        for j, o in enumerate(self.opciones):
            o.estado("elegida" if j == i else "muda")
            o.config(cursor="arrow")
        self.msg.config(text="Respuesta enviada. Esperando al resto…")

    # ---- vista del admin: conteo en vivo
    def en_vivo(self, d):
        n = max(1, d["n"])
        for i, o in enumerate(self.opciones):
            if "gc" in d:                                      # barra apilada: hombres / mujeres / sin indicar
                o.segmentos_a([d["gc"][g][i] / n for g in GRUPOS], 350)
            else:
                o.barra_a(d["counts"][i] / n, "#BFDBFE", 350)
            o.itemconfig(o.pct, text=str(d["counts"][i]))
        self.msg.config(text=f"Respuestas recibidas: {d['n']} de {d['total']}")

    # ---- resultados
    def resultado(self, d):
        if self.qid is None:
            return
        cancelar(self, "cuenta")
        self.activa = False
        yo, ok, total = self.app.nombre, d["ok"], d["total"]
        elegida = d["resp"].get(yo)
        gc = d.get("gc")                                       # solo el admin recibe el desglose por género
        for i, o in enumerate(self.opciones):
            frac = d["counts"][i] / total if total else 0
            if i == ok:
                o.estado("correcta"); color = "#BBF7D0"
            elif i == elegida:
                o.estado("incorrecta"); color = "#FECACA"
            else:
                o.estado("muda"); color = "#E2E8F0"
            o.config(cursor="arrow")
            if gc:
                o.segmentos_a([gc[g][i] / total if total else 0 for g in GRUPOS], 700, retraso=120 * i)
            else:
                o.barra_a(frac, color, 700, retraso=120 * i)
            o.pct_a(frac * 100, 700, retraso=120 * i)
        if not self.interactiva:
            self.msg.config(text=f"{d['counts'][ok]} de {total} respondieron correctamente.", fg=TEXTO_2)
        elif elegida is None:
            self.msg.config(text="No respondiste a tiempo.", fg="#B45309")
        elif elegida == ok:
            self.msg.config(text=f"¡Correcto!  +{d['delta'].get(yo, 0)} puntos", fg="#15803D")
        else:
            self.msg.config(text="Respuesta incorrecta.", fg="#B91C1C")


class Compositor(tk.Frame):
    """Formulario del administrador para crear y lanzar una pregunta."""

    def __init__(self, padre, app):
        super().__init__(padre, bg=PANEL)
        self.app, self.correcta, self.segundos = app, 0, 20
        tk.Label(self, text="NUEVA PREGUNTA", bg=PANEL, fg=TEXTO_2, font=FUENTE_S, anchor="w").pack(
            fill="x", padx=20, pady=(16, 4))
        self.q = tk.Text(self, height=3, font=FUENTE, wrap="word", relief="flat", bg=PANEL, fg=TEXTO,
                         insertbackground=TEXTO, highlightthickness=1, highlightbackground=BORDE,
                         highlightcolor=AZUL, padx=8, pady=6)
        self.q.pack(fill="x", padx=20)
        tk.Label(self, text="RESPUESTAS  ·  marca la correcta", bg=PANEL, fg=TEXTO_2, font=FUENTE_S,
                 anchor="w").pack(fill="x", padx=20, pady=(14, 4))
        self.entradas, self.radios = [], []
        for i in range(4):
            fila = tk.Frame(self, bg=PANEL); fila.pack(fill="x", padx=20, pady=3)
            c = tk.Canvas(fila, width=26, height=26, bg=PANEL, highlightthickness=0, cursor="hand2")
            c.pack(side="left", padx=(0, 8))
            c.anillo = c.create_oval(2, 2, 24, 24, outline=GRIS, width=2)
            c.punto = c.create_oval(13, 13, 13, 13, fill=VERDE, outline="")
            c.r = 0.0
            c.bind("<Button-1>", lambda e, i=i: self.elegir(i))
            tk.Label(fila, text="ABCD"[i], bg=PANEL, fg=TEXTO_2, font=FUENTE_B, width=2).pack(side="left")
            e = crear_entry(fila); e.pack(side="left", fill="x", expand=True, ipady=5)
            self.radios.append(c); self.entradas.append(e)
        self.elegir(0, False)

        fila_t = tk.Frame(self, bg=PANEL); fila_t.pack(fill="x", padx=20, pady=(14, 0))
        tk.Label(fila_t, text="TIEMPO", bg=PANEL, fg=TEXTO_2, font=FUENTE_S).pack(side="left")
        Boton(fila_t, "+", lambda: self.tiempo(5), bg=BORDE, fg=TEXTO, hover=GRIS, padx=12, pady=2).pack(side="right")
        self.lbl_t = tk.Label(fila_t, text="20 s", bg=PANEL, fg=TEXTO, font=FUENTE_B, width=6)
        self.lbl_t.pack(side="right")
        Boton(fila_t, "−", lambda: self.tiempo(-5), bg=BORDE, fg=TEXTO, hover=GRIS, padx=12, pady=2).pack(side="right")
        Boton(self, "Lanzar pregunta", self.lanzar).pack(fill="x", padx=20, pady=18)

    def elegir(self, i, animado=True):
        self.correcta = i
        for j, c in enumerate(self.radios):
            r0, r1 = c.r, 7.0 if j == i else 0.0
            c.itemconfig(c.anillo, outline=VERDE if j == i else GRIS)

            def paso(t, c=c, r0=r0, r1=r1):
                c.r = r0 + (r1 - r0) * t
                c.coords(c.punto, 13 - c.r, 13 - c.r, 13 + c.r, 13 + c.r)
            if animado:
                animar(c, 170, paso, clave="dot")
            else:
                paso(1.0)

    def tiempo(self, d):
        self.segundos = max(10, min(60, self.segundos + d))
        self.lbl_t.config(text=f"{self.segundos} s")

    def lanzar(self):
        q = self.q.get("1.0", "end").strip()
        opts = [e.get().strip() for e in self.entradas]
        if not q or not all(opts):
            self.app.toast("Escribe la pregunta y las 4 respuestas", ROJO)
            return
        self.app.enviar_cmd("@PREG", json.dumps({"q": q, "opts": opts, "ok": self.correcta, "t": self.segundos}))

    def limpiar(self):
        self.q.delete("1.0", "end")
        for e in self.entradas:
            e.delete(0, "end")
        self.elegir(0)


class PanelPregunta(tk.Frame):
    """Pestaña 'Pregunta' del admin: formulario <-> vista en vivo, con slide entre ambos."""

    def __init__(self, padre, app):
        super().__init__(padre, bg=PANEL)
        self.app, self.modo = app, "revelar"
        self.pag = Paginas(self, 2, PANEL); self.pag.pack(fill="both", expand=True)
        self.comp = Compositor(self.pag.paginas[0], app); self.comp.pack(fill="both", expand=True)
        vivo = self.pag.paginas[1]
        self.vista = VistaPregunta(vivo, app, False); self.vista.pack(fill="x")
        self.btn = Boton(vivo, "Revelar ahora", self._accion); self.btn.pack(fill="x", padx=20, pady=(0, 12))

    def _accion(self):
        if self.modo == "revelar":
            self.app.enviar_cmd("@REVELAR")
        else:
            self.comp.limpiar()
            self.pag.ir(0)

    def al_lanzar(self, d):
        self.modo = "revelar"
        self.btn.config(text="Revelar ahora")
        self.vista.mostrar(d)
        self.pag.ir(1)

    def al_resultado(self, d):
        if self.vista.qid is None:
            return
        self.vista.resultado(d)
        self.modo = "nueva"
        self.btn.config(text="Nueva pregunta")


class Moderacion(tk.Frame):
    """Lista de participantes con botones de silenciar y expulsar."""

    def __init__(self, padre, app):
        super().__init__(padre, bg=PANEL)
        self.app, self.filas = app, []
        tk.Label(self, text="PARTICIPANTES", bg=PANEL, fg=TEXTO_2, font=FUENTE_S, anchor="w").pack(
            fill="x", padx=20, pady=(16, 8))
        self.zona = tk.Frame(self, bg=PANEL, width=ANCHO_OP, height=9 * 46)
        self.zona.pack(padx=20)
        self.vacio = tk.Label(self.zona, text="No hay participantes conectados.", bg=PANEL, fg=TEXTO_2, font=FUENTE)
        Boton(self, "Reiniciar ranking", lambda: app.enviar_cmd("@RESETRANK"), bg=BORDE, fg=TEXTO,
              hover=GRIS).pack(fill="x", padx=20, pady=12)

    def refrescar(self, animar_filas=False):
        for f in self.filas:
            destruir(f)
        self.filas = []
        a = self.app
        nombres = sorted((n for n in a.conectados if n not in a.admins and n != a.nombre), key=str.lower)
        if nombres:
            self.vacio.place_forget()
        else:
            self.vacio.place(x=0, y=4)
        for i, n in enumerate(nombres[:9]):
            f = tk.Frame(self.zona, bg="#F8FAFC", highlightbackground=BORDE, highlightthickness=1,
                         width=ANCHO_OP, height=40)
            f.pack_propagate(False)
            Boton(f, "Expulsar", lambda n=n: a.enviar_cmd("@KICK", n), bg=ROJO, hover="#DC2626",
                  font=FUENTE_S, padx=8, pady=3).pack(side="right", padx=(0, 6))
            mudo = n in a.silenciados
            Boton(f, "Quitar silencio" if mudo else "Silenciar", lambda n=n: a.enviar_cmd("@MUTE", n),
                  bg=GRIS if mudo else AMBAR, fg=TEXTO if mudo else "#451A03",
                  hover="#94A3B8" if mudo else "#D97706", font=FUENTE_S, padx=8, pady=3).pack(side="right", padx=6)
            tk.Label(f, text=n, bg="#F8FAFC", fg=color_de(n), font=FUENTE_B, anchor="w").pack(
                side="left", padx=10, fill="x", expand=True)
            f._x = ANCHO_OP + 20 if animar_filas else 0
            f.place(x=f._x, y=i * 46)
            if animar_filas:
                deslizar(f, 0, dur=420, retraso=80 * i)
            self.filas.append(f)


class PaginaRanking(tk.Frame):
    """Clasificación: las filas entran en cascada y las barras crecen."""

    def __init__(self, padre, app):
        super().__init__(padre, bg=PANEL)
        self.app, self.filas = app, []
        tk.Label(self, text="CLASIFICACIÓN", bg=PANEL, fg=TEXTO_2, font=FUENTE_S, anchor="w").pack(
            fill="x", padx=20, pady=(16, 8))
        self.zona = tk.Frame(self, bg=PANEL, width=ANCHO_OP, height=10 * 46)
        self.zona.pack(padx=20)
        self.vacio = tk.Label(self.zona, text="Aún no hay puntuaciones.", bg=PANEL, fg=TEXTO_2, font=FUENTE)

    def mostrar(self, ranking, animado=True):
        for f in self.filas:
            destruir(f)
        self.filas = []
        if ranking:
            self.vacio.place_forget()
        else:
            self.vacio.place(x=0, y=4)
        maximo = max([p for _, p in ranking], default=0) or 1
        medallas = ["#EAB308", "#94A3B8", "#B45309"]
        for i, (n, p) in enumerate(ranking[:10]):
            c = tk.Canvas(self.zona, width=ANCHO_OP, height=40, bg=PANEL, highlightthickness=0)
            c.create_rectangle(0, 0, ANCHO_OP - 1, 39, fill="#F8FAFC", outline=BORDE)
            barra = c.create_rectangle(1, 1, 1, 39, fill="#DBEAFE", outline="")
            c.create_oval(8, 8, 32, 32, fill=medallas[i] if i < 3 else GRIS, outline="")
            c.create_text(20, 20, text=str(i + 1), fill=BLANCO, font=FUENTE_B)
            c.create_text(42, 20, anchor="w", text=n + ("  (tú)" if n == self.app.nombre else ""),
                          fill=TEXTO, font=FUENTE_B)
            pts = c.create_text(ANCHO_OP - 10, 20, anchor="e", text=f"{p} pts", fill=TEXTO_2, font=FUENTE_B)
            c._x = ANCHO_OP + 20 if animado else 0
            c.place(x=c._x, y=i * 46)
            if animado:
                deslizar(c, 0, dur=420, retraso=90 * i)
                animar(c, 700, lambda t, c=c, b=barra, p=p: c.coords(b, 1, 1, 1 + (ANCHO_OP - 3) * (p / maximo) * t, 39),
                       clave="barra", retraso=90 * i + 150)
                animar(c, 700, lambda t, c=c, k=pts, p=p: c.itemconfig(k, text=f"{round(p * t)} pts"),
                       clave="pts", retraso=90 * i + 150)
            else:
                c.coords(barra, 1, 1, 1 + (ANCHO_OP - 3) * (p / maximo), 39)
            self.filas.append(c)


# =====================================================================
#  Gráficas (Canvas propio: se redibujan al cambiar de tamaño y animan los cambios)
# =====================================================================
class Lienzo(tk.Canvas):
    """Base de las gráficas. Guarda el modelo a dibujar y anima suavemente los cambios de valores."""

    def __init__(self, padre, alto=200):
        super().__init__(padre, bg=PANEL, highlightthickness=0, height=alto)
        self.modelo, self.mostrados = None, []
        self.bind("<Configure>", lambda e: self.pintar())

    def poner(self, modelo):
        self.modelo = modelo
        nuevos = self.aplanar(modelo)
        origen = self.mostrados if len(self.mostrados) == len(nuevos) else [0.0] * len(nuevos)

        def paso(t):
            self.mostrados = [a + (b - a) * t for a, b in zip(origen, nuevos)]
            self.pintar()
        animar(self, 450, paso, clave="g")

    def pintar(self):
        if not self.modelo:
            return
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        if w > 60 and h > 60:
            self.dibujar(w, h, iter(self.mostrados))

    def leyenda(self, series, x, y):
        for nombre, color in series:
            self.create_rectangle(x, y, x + 10, y + 10, fill=color, outline="")
            self.create_text(x + 15, y + 5, text=nombre, anchor="w", fill=TEXTO_2, font=("Segoe UI", 8))
            x += 30 + 6 * len(nombre)

    def sin_datos(self, w, h, texto):
        self.create_text(w / 2, h / 2, text=texto, fill=TEXTO_2, font=FUENTE)


class GraficaBarras(Lienzo):
    """Barras verticales agrupadas.
    modelo = {"cats": [...], "series": [(nombre, color, [valor por categoría])], "max": 100, "vacio": "texto"}"""

    def aplanar(self, m):
        return [float(vals[ci]) for ci in range(len(m["cats"])) for _, _, vals in m["series"]]

    def dibujar(self, w, h, it):
        m = self.modelo
        cats, series, vmax = m["cats"], m["series"], m["max"] or 1
        izq, der, aba = 34, 10, 30
        arr = 32 if len(series) > 1 else 14
        ancho, alto = w - izq - der, h - arr - aba
        for k in range(5):                                             # rejilla y eje vertical
            y = arr + alto * (1 - k / 4)
            self.create_line(izq, y, w - der, y, fill=GRIS if k == 0 else BORDE)
            self.create_text(izq - 6, y, text=f"{vmax * k / 4:g}", anchor="e", fill=TEXTO_2, font=("Segoe UI", 8))
        if not cats:
            return self.sin_datos(w, h, m.get("vacio", "Aún no hay datos"))
        if len(series) > 1:
            self.leyenda([(n, c) for n, c, _ in series], izq, 4)
        ns = len(series)
        banda = ancho / len(cats)
        bw = max(6, min(34, banda * 0.78 / ns))
        for ci, cat in enumerate(cats):
            x0 = izq + banda * ci + (banda - bw * ns) / 2
            for si, (_, color, _) in enumerate(series):
                v = next(it, 0.0)
                alt = alto * min(1.0, v / vmax)
                x = x0 + si * bw
                self.create_rectangle(x + 1, arr + alto - alt, x + bw - 1, arr + alto, fill=color, outline="")
                if v >= 0.5 and bw >= 14:
                    self.create_text(x + bw / 2, arr + alto - alt - 7, text=f"{v:.0f}", fill=TEXTO,
                                     font=("Segoe UI", 8, "bold"))
            self.create_text(izq + banda * (ci + .5), h - aba + 15, text=cat, fill=TEXTO, font=FUENTE_S)


class GraficaComparacion(Lienzo):
    """Barras horizontales: una fila por métrica y una barra por grupo.
    modelo = {"series": [(nombre, color)], "filas": [(titulo, formato, tope, [valor por serie])], "vacio": "texto"}"""

    def aplanar(self, m):
        return [float(v) for f in m["filas"] for v in f[3]]

    def dibujar(self, w, h, it):
        m = self.modelo
        series, filas = m["series"], m["filas"]
        if not filas:
            return self.sin_datos(w, h, m.get("vacio", "Aún no hay datos"))
        izq, der, ns = 150, 64, len(series)
        arr = 24 if ns > 1 else 4
        if ns > 1:
            self.leyenda(series, izq, 6)
        alto_f = (h - arr - 4) / len(filas)
        bh = max(5, min(14, (alto_f - 10) / ns))
        for fi, (titulo, fmt, tope, _) in enumerate(filas):
            y0 = arr + fi * alto_f
            if fi:
                self.create_line(8, y0, w - 8, y0, fill=BORDE)
            self.create_text(10, y0 + alto_f / 2, text=titulo, anchor="w", fill=TEXTO, font=FUENTE_S)
            for si, (_, color) in enumerate(series):
                v = next(it, 0.0)
                y = y0 + (alto_f - bh * ns) / 2 + si * bh
                largo = (w - izq - der) * min(1.0, v / tope) if tope else 0.0
                self.create_rectangle(izq, y + 1, izq + max(largo, 1), y + bh - 1, fill=color, outline="")
                self.create_text(izq + largo + 6, y + bh / 2, text=fmt.format(v), anchor="w", fill=TEXTO_2,
                                 font=("Segoe UI", 8))


class VentanaMetricas(tk.Toplevel):
    """Panel del administrador: participación e interés por pregunta, con opción de separar por género."""

    def __init__(self, app):
        super().__init__(app.root)
        self.app, self.separar, self.sel, self.datos = app, False, None, app.met
        self.title("Métricas de participación e interés")
        self.geometry("1060x740")
        self.minsize(940, 660)
        self.configure(bg=BG)
        self.protocol("WM_DELETE_WINDOW", self.cerrar)

        cab = tk.Frame(self, bg=PANEL, highlightbackground=BORDE, highlightthickness=1); cab.pack(fill="x")
        tk.Label(cab, text="Métricas de participación e interés", bg=PANEL, fg=TEXTO, font=FUENTE_T).pack(
            side="left", padx=18, pady=12)
        Boton(cab, "Exportar CSV", self.exportar, pady=6).pack(side="right", padx=(6, 14), pady=8)
        Boton(cab, "Reiniciar", self.reiniciar, bg=BORDE, fg=TEXTO, hover=GRIS, pady=6).pack(
            side="right", padx=6, pady=8)
        self.sw = Interruptor(cab, PANEL, self._al_separar); self.sw.pack(side="right", padx=(6, 8))
        tk.Label(cab, text="Separar por género", bg=PANEL, fg=TEXTO, font=FUENTE).pack(side="right")

        fila = tk.Frame(self, bg=BG); fila.pack(fill="x", padx=11, pady=(14, 0))
        self.kpis = {}
        for i, (clave, titulo) in enumerate((("n", "Preguntas lanzadas"), ("per", "Participantes"),
                                             ("part", "Participación media"), ("idx", "Índice de interés medio"))):
            fila.columnconfigure(i, weight=1, uniform="k")
            c = tk.Frame(fila, bg=PANEL, highlightbackground=BORDE, highlightthickness=1)
            c.grid(row=0, column=i, sticky="ew", padx=5)
            v = tk.Label(c, text="–", bg=PANEL, fg=TEXTO, font=("Segoe UI", 20, "bold"), anchor="w")
            v.pack(fill="x", padx=14, pady=(10, 0))
            sub = tk.Label(c, text=titulo, bg=PANEL, fg=TEXTO_2, font=FUENTE_S, anchor="w")
            sub.pack(fill="x", padx=14, pady=(0, 10))
            self.kpis[clave] = (v, sub)

        cuerpo = tk.Frame(self, bg=BG); cuerpo.pack(fill="both", expand=True, padx=11, pady=(9, 11))
        for i in (0, 1):
            cuerpo.columnconfigure(i, weight=1, uniform="c")
            cuerpo.rowconfigure(i, weight=1, uniform="r")
        t1 = self._tarjeta(cuerpo, "Índice de interés por pregunta", 0, 0)
        self.g_indice = GraficaBarras(t1); self.g_indice.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        t2 = self._tarjeta(cuerpo, "Respuestas por opción (% de cada grupo)", 0, 1)
        nav = tk.Frame(t2, bg=PANEL); nav.pack(fill="x", padx=14)
        Boton(nav, "◀", lambda: self._mover(-1), bg=BORDE, fg=TEXTO, hover=GRIS, font=FUENTE,
              padx=10, pady=1).pack(side="left")
        Boton(nav, "▶", lambda: self._mover(1), bg=BORDE, fg=TEXTO, hover=GRIS, font=FUENTE,
              padx=10, pady=1).pack(side="right")
        self.lbl_sel = tk.Label(nav, text="", bg=PANEL, fg=TEXTO_2, font=FUENTE_S, anchor="w", justify="left",
                                wraplength=330)
        self.lbl_sel.pack(side="left", fill="x", expand=True, padx=8)
        self.g_resp = GraficaBarras(t2); self.g_resp.pack(fill="both", expand=True, padx=10, pady=(4, 10))
        t3 = self._tarjeta(cuerpo, "Comparación entre grupos (todas las preguntas)", 1, 0, 2)
        self.g_comp = GraficaComparacion(t3); self.g_comp.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        self.actualizar()

    def _tarjeta(self, padre, titulo, fila, col, ancho=1):
        t = tk.Frame(padre, bg=PANEL, highlightbackground=BORDE, highlightthickness=1)
        t.grid(row=fila, column=col, columnspan=ancho, sticky="nsew", padx=5, pady=5)
        tk.Label(t, text=titulo, bg=PANEL, fg=TEXTO, font=FUENTE_B, anchor="w").pack(fill="x", padx=14, pady=(10, 4))
        return t

    # ---- acciones
    def _al_separar(self, v):
        self.separar = v
        self.actualizar()

    def _indice_sel(self, temas):
        ids = [t["id"] for t in temas]
        return ids.index(self.sel) if self.sel in ids else len(temas) - 1      # por defecto, la última pregunta

    def _mover(self, d):
        temas = self.datos.get("temas", [])
        if not temas:
            return
        i = max(0, min(len(temas) - 1, self._indice_sel(temas) + d))
        self.sel = None if i == len(temas) - 1 else temas[i]["id"]              # en la última, sigue a las nuevas
        self.actualizar()

    def reiniciar(self):
        if messagebox.askyesno("Reiniciar métricas", "Se borrarán las métricas de las preguntas anteriores. ¿Continuar?",
                               parent=self):
            self.sel = None
            self.app.enviar_cmd("@RESETMET")

    def exportar(self):
        temas = self.datos.get("temas", [])
        if not temas:
            self.app.toast("Aún no hay métricas para exportar", ROJO)
            return
        ruta = filedialog.asksaveasfilename(parent=self, defaultextension=".csv", initialfile="metricas_chat.csv",
                                            filetypes=[("CSV", "*.csv")])
        if not ruta:
            return
        try:
            with open(ruta, "w", newline="", encoding="utf-8-sig") as f:
                w = csv.writer(f)
                w.writerow(["pregunta", "texto", "grupo", "personas", "respondieron", "participacion_pct", "aciertos",
                            "acierto_pct", "tiempo_medio_s", "mensajes", "palabras", "mensajes_por_persona",
                            "indice_interes", "resp_A", "resp_B", "resp_C", "resp_D"])
                for t in temas:
                    for c in ("H", "M", "N", "T"):
                        g = grupo(t, c)
                        d = derivar(g, t["t"])
                        w.writerow([t["id"], t["q"], "Todos" if c == "T" else NOM_G[c], g["total"], g["resp"],
                                    round(d["part"], 1), g["ok"], round(d["acierto"], 1), round(d["tiempo"], 2),
                                    g["msgs"], g["words"], round(d["msgs"], 2),
                                    "" if d["indice"] is None else round(d["indice"], 1), *g["counts"]])
            self.app.toast("CSV guardado", VERDE)
        except OSError:
            self.app.toast("No se pudo guardar el archivo", ROJO)

    def cerrar(self):
        self.app.ventana_met = None
        destruir(self)

    # ---- datos -> gráficas
    def _series(self, temas):
        if not self.separar:
            return [("T", "Todos")]
        usados = [g for g in GRUPOS if any(grupo(t, g)["total"] for t in temas)]
        return [(g, NOM_G[g]) for g in (usados or ("H", "M"))]

    def _kpi(self, clave, valor, texto=None):
        v, sub = self.kpis[clave]
        v.config(text=valor)
        if texto:
            sub.config(text=texto)

    def actualizar(self, datos=None):
        if datos is not None:
            self.datos = datos
        temas = self.datos.get("temas", [])
        per = self.datos.get("personas", {})
        series = self._series(temas)

        d = agregado(temas, "T")
        self._kpi("n", str(len(temas)))
        self._kpi("per", str(sum(per.values())),
                  f"Participantes (H {per.get('H', 0)} · M {per.get('M', 0)} · N {per.get('N', 0)})")
        self._kpi("part", f"{d['part']:.0f}%")
        self._kpi("idx", f"{d['indice']:.0f}" if temas else "–")

        vis = temas[-12:]                                                       # las últimas 12 preguntas
        self.g_indice.poner({
            "cats": [f"P{t['id']}" for t in vis], "max": 100,
            "series": [(nom, COL_G[c], [derivar(grupo(t, c), t["t"])["indice"] or 0.0 for t in vis])
                       for c, nom in series],
            "vacio": "Lanza una pregunta para ver el índice de interés."})

        if temas:
            i = self._indice_sel(temas)
            t = temas[i]
            en_curso = " (en curso)" if t["activa"] else ""
            self.lbl_sel.config(text=f"Pregunta {i + 1} de {len(temas)}{en_curso}: {t['q'][:90]}")
            ser = []
            for c, nom in series:
                counts = grupo(t, c)["counts"]
                tot = sum(counts) or 1
                ser.append((nom, COL_G[c], [100.0 * x / tot for x in counts]))
            self.g_resp.poner({"cats": [f"{'ABCD'[k]}{' ✓' if k == t['ok'] else ''}" for k in range(4)],
                               "series": ser, "max": 100})
        else:
            self.lbl_sel.config(text="Aún no hay preguntas")
            self.g_resp.poner({"cats": [], "series": [], "max": 100, "vacio": "Aún no hay respuestas."})

        if temas:
            cols = [agregado(temas, c) for c, _ in series]

            def fila(titulo, fmt, clave, tope=None):
                vals = [c[clave] for c in cols]
                return (titulo, fmt, tope or (max(vals) * 1.25 or 1.0), vals)
            self.g_comp.poner({
                "series": [(nom, COL_G[c]) for c, nom in series],
                "filas": [fila("Participación", "{:.0f}%", "part", 100),
                          fila("Acierto", "{:.0f}%", "acierto", 100),
                          fila("Tiempo de respuesta", "{:.1f} s", "tiempo"),
                          fila("Mensajes por persona", "{:.1f}", "msgs"),
                          fila("Índice de interés", "{:.0f}", "indice", 100)]})
        else:
            self.g_comp.poner({"series": [], "filas": [], "vacio": "Aún no hay datos para comparar."})


# =====================================================================
#  Aplicación
# =====================================================================
class App:
    def __init__(self):
        self.root = r = tk.Tk()
        r.title("Chat corporativo")
        r.geometry("1000x680")
        r.minsize(900, 600)
        r.configure(bg=SIDE)
        st = ttk.Style(); st.theme_use("clam")
        st.configure("Vertical.TScrollbar", background=BORDE, troughcolor=PANEL, bordercolor=PANEL,
                     arrowcolor=TEXTO_2, relief="flat")
        self.s, self.nombre, self.es_admin, self.conectado = None, "", False, False
        self.cola = queue.Queue()                      # el hilo receptor no toca Tkinter: usa la cola
        self.vistos, self.conectados, self.bloqueados = set(), set(), set()
        self.admins, self.silenciados = set(), set()
        self.filas, self.sel = {}, None
        self.contador = itertools.count()
        self.toast_lbl, self.datos_ranking = None, []
        self.drawer_x, self.drawer_abierto, self.alto_clave = 0.0, False, 1
        self.buffer_inicial = ""
        self.genero = None                             # "H" | "M" | "N" (los administradores no tienen)
        self.met, self.ventana_met = {"temas": [], "personas": {}}, None
        self._login()
        r.protocol("WM_DELETE_WINDOW", self.cerrar)

    # ------------------------------------------------------------ login
    def _login(self):
        self.login = tk.Frame(self.root, bg=SIDE)
        self.login.place(relx=0, rely=0, relwidth=1, relheight=1)
        t = self.tarjeta = tk.Frame(self.login, bg=PANEL, padx=34, pady=30)
        t.place(relx=.5, rely=.5, anchor="center", y=30)
        tk.Frame(t, bg=PANEL, width=320, height=1).pack()
        tk.Label(t, text="Chat corporativo", bg=PANEL, fg=TEXTO, font=("Segoe UI", 18, "bold")).pack(anchor="w")
        tk.Label(t, text="Inicia sesión para continuar", bg=PANEL, fg=TEXTO_2, font=FUENTE).pack(
            anchor="w", pady=(2, 20))
        tk.Label(t, text="Nombre de usuario", bg=PANEL, fg=TEXTO_2, font=FUENTE_S).pack(anchor="w")
        self.e_nombre = crear_entry(t); self.e_nombre.pack(fill="x", ipady=7, pady=(4, 14))
        tk.Label(t, text="Género (solo se usa para las métricas)", bg=PANEL, fg=TEXTO_2, font=FUENTE_S).pack(anchor="w")
        self.sel_genero = Selector(t, [("H", "Hombre"), ("M", "Mujer"), ("N", "No indicar")])
        self.sel_genero.pack(fill="x", pady=(4, 16))
        fila = tk.Frame(t, bg=PANEL); fila.pack(fill="x")
        self.sw = Interruptor(fila, PANEL, self._al_cambiar_admin); self.sw.pack(side="left")
        tk.Label(fila, text="Entrar como administrador", bg=PANEL, fg=TEXTO, font=FUENTE).pack(side="left", padx=10)
        self.caja_clave = tk.Frame(t, bg=PANEL, height=1)
        self.caja_clave.pack(fill="x"); self.caja_clave.pack_propagate(False)
        tk.Label(self.caja_clave, text="Clave de administrador", bg=PANEL, fg=TEXTO_2, font=FUENTE_S).pack(
            anchor="w", pady=(16, 0))
        self.e_clave = crear_entry(self.caja_clave, show="•"); self.e_clave.pack(fill="x", ipady=7, pady=(4, 0))
        self.lbl_error = tk.Label(t, text="", bg=PANEL, fg=ROJO, font=FUENTE_S, anchor="w",
                                  justify="left", wraplength=320)
        self.lbl_error.pack(fill="x", pady=(12, 0))
        Boton(t, "Entrar", self.entrar).pack(fill="x", pady=(8, 0))
        tk.Label(t, text=f"Servidor {HOST}:{PORT}", bg=PANEL, fg=TEXTO_2, font=FUENTE_S).pack(anchor="w", pady=(16, 0))
        for e in (self.e_nombre, self.e_clave):
            e.bind("<Return>", lambda ev: self.entrar())
        self.e_nombre.focus()
        animar(t, 480, lambda k: t.place_configure(y=round(30 * (1 - k))), clave="intro")

    def _al_cambiar_admin(self, v):
        h0, h1 = self.alto_clave, 82 if v else 1

        def paso(t):
            self.alto_clave = h0 + (h1 - h0) * t
            self.caja_clave.config(height=max(1, round(self.alto_clave)))
        animar(self.caja_clave, 320, paso, ease=suave_io, clave="h",
               fin=(lambda: self.e_clave.focus()) if v else None)

    def _error(self, msg):
        self.lbl_error.config(text=msg)
        animar(self.tarjeta, 420, lambda t: self.tarjeta.place_configure(
            x=round(14 * math.sin(t * math.pi * 6) * (1 - t))), ease=lineal, clave="shake")

    def entrar(self):
        nombre = self.e_nombre.get().strip().replace(",", " ").replace("\t", " ")
        clave = self.e_clave.get()
        admin = self.sw.valor
        genero = self.sel_genero.valor
        if not nombre:
            return self._error("Escribe un nombre de usuario.")
        if not admin and genero is None:
            return self._error("Elige una opción de género (o «No indicar»). Solo se usa para las métricas.")
        if admin and not clave:
            return self._error("Escribe la clave de administrador.")
        try:
            s = socket.create_connection((HOST, PORT), timeout=4)
        except OSError:
            return self._error(f"No se pudo conectar a {HOST}:{PORT}. ¿Está encendido el servidor?")
        try:
            s.sendall((f"@ADMIN\t{nombre}\t{clave}\n" if admin else f"@USER\t{nombre}\t{genero}\n").encode())
            buf = b""
            while b"\n" not in buf:                    # el servidor responde @ROL o @ERROR
                d = s.recv(1024)
                if not d:
                    break
                buf += d
        except OSError:
            buf = b""
        linea, _, resto = buf.partition(b"\n")
        texto = linea.decode(errors="replace").strip()
        if not texto.startswith("@ROL"):
            s.close()
            return self._error(texto.split("\t", 1)[1] if texto.startswith("@ERROR") and "\t" in texto
                               else "No se recibió respuesta del servidor.")
        s.settimeout(None)
        self.s, self.nombre, self.es_admin, self.conectado = s, nombre, texto.endswith("ADMIN"), True
        self.genero = None if self.es_admin else genero
        self.buffer_inicial = resto.decode(errors="replace")
        self._construir_app()
        self._transicion()
        threading.Thread(target=self.recibir, daemon=True).start()
        self.root.after(50, self.revisar_cola)

    def _transicion(self):
        login, app = self.login, self.app

        def paso(t):
            app.place_configure(relx=1 - t)
            login.place_configure(relx=-0.25 * t)

        def fin():
            destruir(login)
            app.place_configure(relx=0)
            self.entrada.focus()
        animar(self.root, 560, paso, fin=fin, ease=suave_io, clave="trans")

    # ------------------------------------------------------------ interfaz principal
    def _construir_app(self):
        self.app = tk.Frame(self.root, bg=BG)
        self.app.place(relx=1, rely=0, relwidth=1, relheight=1)
        self._sidebar()
        self._centro()
        self._drawer()
        self.root.bind("<Escape>", lambda e: self.cerrar_drawer())

    def _sidebar(self):
        lat = tk.Frame(self.app, bg=SIDE, width=270)
        lat.pack(side="left", fill="y"); lat.pack_propagate(False)
        tk.Label(lat, text="Chat corporativo", bg=SIDE, fg=BLANCO, font=FUENTE_T, anchor="w").pack(
            fill="x", padx=18, pady=(18, 2))
        tk.Label(lat, text="Mensajería interna", bg=SIDE, fg=SIDE_TXT_2, font=FUENTE_S, anchor="w").pack(
            fill="x", padx=18, pady=(0, 14))
        perfil = tk.Frame(lat, bg=SIDE_2); perfil.pack(fill="x", padx=14)
        av = tk.Canvas(perfil, width=44, height=44, bg=SIDE_2, highlightthickness=0)
        av.pack(side="left", padx=(10, 8), pady=10)
        av.create_oval(2, 2, 42, 42, fill=color_de(self.nombre), outline="")
        av.create_text(22, 22, text=iniciales(self.nombre), fill=BLANCO, font=FUENTE_B)
        datos = tk.Frame(perfil, bg=SIDE_2); datos.pack(side="left", fill="x", expand=True)
        fila_n = tk.Frame(datos, bg=SIDE_2); fila_n.pack(fill="x")
        tk.Label(fila_n, text=self.nombre, bg=SIDE_2, fg=BLANCO, font=FUENTE_B, anchor="w").pack(side="left")
        if self.es_admin:
            tk.Label(fila_n, text="ADMIN", bg=AMBAR, fg="#451A03", font=("Segoe UI", 8, "bold"),
                     padx=5).pack(side="left", padx=6)
        fila_e = tk.Frame(datos, bg=SIDE_2); fila_e.pack(fill="x", pady=(2, 0))
        self.punto = tk.Canvas(fila_e, width=10, height=10, bg=SIDE_2, highlightthickness=0)
        self.punto.pack(side="left", padx=(0, 5))
        self.punto_id = self.punto.create_oval(1, 1, 9, 9, fill=VERDE, outline="")
        self.estado = tk.StringVar(value="Disponible")
        self.color_estado = VERDE
        lbl = tk.Label(fila_e, textvariable=self.estado, bg=SIDE_2, fg=SIDE_TXT_2, font=FUENTE_S, cursor="hand2")
        lbl.pack(side="left")
        for w in (lbl, self.punto):
            w.bind("<Button-1>", self.cambiar_estado)

        tk.Label(lat, text="EQUIPO", bg=SIDE, fg=SIDE_TXT_2, font=("Segoe UI", 9, "bold"), anchor="w").pack(
            fill="x", padx=18, pady=(18, 6))
        self.lista = tk.Frame(lat, bg=SIDE); self.lista.pack(fill="both", expand=True)
        pie = tk.Frame(lat, bg=SIDE); pie.pack(fill="x", padx=14, pady=14)
        Boton(pie, "Bloquear / desbloquear", lambda: self.alternar_bloqueo(), bg=SIDE_2, fg=SIDE_TXT,
              hover="#475569", font=FUENTE).pack(fill="x")
        Boton(pie, "Salir", self.cerrar, bg=SIDE_2, fg=SIDE_TXT, hover="#475569", font=FUENTE).pack(
            fill="x", pady=(6, 0))

    def cambiar_estado(self, e=None):                  # Disponible -> Ocupado -> Ausente (solo visual)
        claves = list(ESTADOS)
        nuevo = claves[(claves.index(self.estado.get()) + 1) % 3]
        self.estado.set(nuevo)
        o, d = self.color_estado, ESTADOS[nuevo]
        self.color_estado = d

        def paso(t):
            self.punto.itemconfig(self.punto_id, fill=mezclar(o, d, t))
        animar(self.punto, 300, paso, clave="estado")

    def _centro(self):
        self.centro = tk.Frame(self.app, bg=BG)
        self.centro.pack(side="left", fill="both", expand=True)
        cab = tk.Frame(self.centro, bg=PANEL, highlightbackground=BORDE, highlightthickness=1)
        cab.pack(fill="x")
        tk.Label(cab, text="# General", bg=PANEL, fg=TEXTO, font=FUENTE_T, anchor="w").pack(
            side="left", padx=18, pady=12)
        self.btn_drawer = Boton(cab, "Panel admin" if self.es_admin else "Trivia", self.alternar_drawer, pady=6)
        self.btn_drawer.pack(side="right", padx=14, pady=8)
        self.mision = SalaMision(self)
        Boton(cab, "Misión en vivo", self.mision.mostrar, bg="#0F766E",
              hover="#115E59", pady=6).pack(side="right", padx=4, pady=8)
        self.enviar_cmd("@MISION_VER")
        if self.es_admin:
            Boton(cab, "Métricas", self.abrir_metricas, bg=SIDE_2, hover="#475569", pady=6).pack(
                side="right", padx=(0, 2), pady=8)
        self.lbl_online = tk.Label(cab, text="0 en línea", bg=PANEL, fg=TEXTO_2, font=FUENTE_S)
        self.lbl_online.pack(side="right", padx=6)

        abajo = tk.Frame(self.centro, bg=BG); abajo.pack(side="bottom", fill="x", padx=16, pady=(0, 16))
        self.entrada = crear_entry(abajo)
        self.entrada.pack(side="left", fill="x", expand=True, ipady=8)
        self.entrada.bind("<Return>", self.enviar)
        Boton(abajo, "Enviar", self.enviar).pack(side="left", padx=(8, 0))

        marco = tk.Frame(self.centro, bg=PANEL, highlightbackground=BORDE, highlightthickness=1)
        marco.pack(fill="both", expand=True, padx=16, pady=(14, 8))
        self.caja = tk.Text(marco, state="disabled", wrap="word", bg=PANEL, fg=TEXTO, font=FUENTE,
                            relief="flat", padx=14, pady=12, cursor="arrow", spacing1=3, spacing3=3,
                            highlightthickness=0)
        barra = ttk.Scrollbar(marco, command=self.caja.yview)
        self.caja.configure(yscrollcommand=barra.set)
        barra.pack(side="right", fill="y"); self.caja.pack(fill="both", expand=True)

    def _drawer(self):
        d = self.drawer = tk.Frame(self.centro, bg=PANEL, highlightbackground=BORDE, highlightthickness=1)
        d.place(relx=1, x=0, rely=0, relheight=1, width=DRAWER_W)
        cab = tk.Frame(d, bg=PANEL); cab.pack(fill="x")
        tk.Label(cab, text="Panel de administración" if self.es_admin else "Trivia", bg=PANEL, fg=TEXTO,
                 font=FUENTE_T).pack(side="left", padx=18, pady=12)
        Boton(cab, "✕", self.cerrar_drawer, bg=PANEL, fg=TEXTO_2, hover=BORDE, font=FUENTE,
              padx=10, pady=2).pack(side="right", padx=10)
        nombres = ["Pregunta", "Moderar", "Ranking"] if self.es_admin else ["Pregunta", "Ranking"]
        barra = tk.Frame(d, bg=PANEL); barra.pack(fill="x")
        self.tabs = []
        for i, n in enumerate(nombres):
            barra.columnconfigure(i, weight=1, uniform="t")
            t = tk.Label(barra, text=n, bg=PANEL, fg=TEXTO_2, font=FUENTE_B, pady=10, cursor="hand2")
            t.grid(row=0, column=i, sticky="ew")
            t.bind("<Button-1>", lambda e, i=i: self.ir_tab(i))
            self.tabs.append(t)
        self.ind = tk.Frame(barra, bg=AZUL, height=3)
        self.ind.place(relx=0, rely=1.0, anchor="sw", relwidth=1 / len(nombres))
        tk.Frame(d, bg=BORDE, height=1).pack(fill="x")
        self.pag = Paginas(d, len(nombres), PANEL, on_mover=self._mover_tabs)
        self.pag.pack(fill="both", expand=True)
        if self.es_admin:
            self.panel_adm = PanelPregunta(self.pag.paginas[0], self); self.panel_adm.pack(fill="both", expand=True)
            self.moderacion = Moderacion(self.pag.paginas[1], self); self.moderacion.pack(fill="both", expand=True)
        else:
            self.vista = VistaPregunta(self.pag.paginas[0], self, True); self.vista.pack(fill="both", expand=True)
        self.ranking = PaginaRanking(self.pag.paginas[-1], self); self.ranking.pack(fill="both", expand=True)

    def _mover_tabs(self, pos):
        n = len(self.tabs)
        self.ind.place_configure(relx=pos / n)
        for i, t in enumerate(self.tabs):
            t.config(fg=mezclar(TEXTO_2, AZUL, max(0.0, 1 - abs(i - pos))))

    def ir_tab(self, i):
        self.pag.ir(i)
        if self.es_admin and i == 1:
            self.moderacion.refrescar(True)
        elif i == len(self.tabs) - 1:
            self.ranking.mostrar(self.datos_ranking, True)

    def _mover_drawer(self, destino):
        origen = self.drawer_x

        def paso(t):
            self.drawer_x = origen + (destino - origen) * t
            self.drawer.place_configure(x=round(self.drawer_x))
        animar(self.drawer, 360, paso, clave="drawer")

    def abrir_drawer(self, tab=None):
        if tab is not None and self.pag.indice != tab:
            self.ir_tab(tab)
        self.drawer_abierto = True
        self._mover_drawer(-DRAWER_W)

    def cerrar_drawer(self):
        if self.drawer_abierto:
            self.drawer_abierto = False
            self._mover_drawer(0)
            self.entrada.focus()

    def alternar_drawer(self):
        self.cerrar_drawer() if self.drawer_abierto else self.abrir_drawer()

    def abrir_metricas(self):
        v = self.ventana_met
        if v is not None and v.winfo_exists():
            v.lift(); v.focus_force()
            return
        self.ventana_met = VentanaMetricas(self)

    # ------------------------------------------------------------ avisos emergentes
    def toast(self, texto, color=SIDE_2):
        if self.toast_lbl is not None:
            destruir(self.toast_lbl)
        lbl = self.toast_lbl = tk.Label(self.centro, text=texto, bg=color, fg=BLANCO, font=FUENTE_B, padx=18, pady=9)
        lbl._y = -50
        lbl.place(relx=.5, y=-50, anchor="n")
        mover_y(lbl, 14, dur=320, ease=suave)

        def salir():                                   # se agenda en root: el toast puede haberse destruido antes
            if lbl.winfo_exists():
                mover_y(lbl, -50, dur=280, fin=lambda: destruir(lbl))
        self.root.after(2800, salir)

    def pulsar(self):                                  # el botón parpadea para llamar la atención
        b = self.btn_drawer

        def paso(t):
            b.actual = mezclar(AZUL, AMBAR, abs(math.sin(t * math.pi * 3)))
            b.config(bg=b.actual)
        animar(b, 1300, paso, ease=lineal, clave="pulso",
               fin=lambda: (b.config(bg=b.base), setattr(b, "actual", b.base)))

    # ------------------------------------------------------------ chat
    def _insertar(self, partes):
        """partes = [(texto, color_final, fuente, fondo_final|None, justify|None)]; el texto aparece con fundido."""
        cj, fades = self.caja, []
        cj.config(state="normal")
        for texto, fg, fuente, bg, just in partes:
            tag = f"p{next(self.contador)}"
            op = dict(foreground=PANEL, font=fuente)
            if bg:
                op["background"] = PANEL
            if just:
                op["justify"] = just
            cj.tag_config(tag, **op)
            cj.insert("end", texto, tag)
            fades.append((tag, fg, bg))
        cj.insert("end", "\n")
        cj.config(state="disabled")
        cj.see("end")

        def paso(t):
            for tag, fg, bg in fades:
                o = {"foreground": mezclar(PANEL, fg, t)}
                if bg:
                    o["background"] = mezclar(PANEL, bg, t)
                cj.tag_config(tag, **o)
        animar(cj, 320, paso, clave=f"f{next(self.contador)}")

    def aviso(self, texto, hora=None):
        hora = hora or datetime.now().strftime("%H:%M")
        self._insertar([(f"{texto}  ·  {hora}", TEXTO_2, ("Segoe UI", 9, "italic"), None, "center")])

    def linea_chat(self, hora, quien, texto):
        partes = [(f"{hora}  ", TEXTO_2, FUENTE_S, None, None),
                  ("Tú" if quien == self.nombre else quien, color_de(quien), FUENTE_B, None, None)]
        if quien in self.admins:
            partes.append((" ADMIN ", "#92400E", ("Segoe UI", 8, "bold"), "#FEF3C7", None))
        partes.append(("  " + texto, TEXTO, FUENTE, None, None))
        self._insertar(partes)

    def enviar(self, event=None):
        texto = self.entrada.get().strip()
        if not texto:
            return
        try:
            self.s.sendall((texto + "\n").encode())
            self.linea_chat(datetime.now().strftime("%H:%M"), self.nombre, texto)
        except OSError:
            self.aviso("No se pudo enviar: conexión cerrada")
        self.entrada.delete(0, "end")

    def enviar_cmd(self, cmd, arg=""):
        try:
            self.s.sendall(f"{cmd}\t{arg}\n".encode())
        except OSError:
            self.toast("Conexión cerrada", ROJO)

    # ------------------------------------------------------------ lista del equipo (filas animadas)
    def actualizar_usuarios(self):
        nombres = sorted((n for n in self.vistos if n != self.nombre),
                         key=lambda n: (n not in self.conectados, n.lower()))
        nuevos = 0
        for i, n in enumerate(nombres):
            if n not in self.filas:
                lbl = tk.Label(self.lista, text="", bg=SIDE, fg=SIDE_TXT, font=FUENTE, anchor="w", padx=18,
                               cursor="hand2")
                lbl.nombre, lbl.hover, lbl.cur_bg, lbl._x, lbl._y = n, False, SIDE, -280, i * ROW_H
                lbl.place(x=-280, y=lbl._y, relwidth=1, height=ROW_H)
                lbl.bind("<Button-1>", lambda e, n=n: self.seleccionar(n))
                lbl.bind("<Double-Button-1>", lambda e, n=n: self.alternar_bloqueo(n))
                lbl.bind("<Enter>", lambda e, l=lbl: (setattr(l, "hover", True), self._pintar_fila(l)))
                lbl.bind("<Leave>", lambda e, l=lbl: (setattr(l, "hover", False), self._pintar_fila(l)))
                self.filas[n] = lbl
                deslizar(lbl, 0, dur=420, retraso=70 * nuevos)
                nuevos += 1
        for n in list(self.filas):
            if n not in nombres:
                lbl = self.filas.pop(n)
                deslizar(lbl, -280, dur=260, fin=lambda lbl=lbl: destruir(lbl))
        for i, n in enumerate(nombres):
            lbl = self.filas[n]
            marca = "⊘" if n in self.bloqueados else ("●" if n in self.conectados else "○")
            lbl.config(text=f"{marca}   {n}" + ("  ★" if n in self.admins else ""))
            if n in self.bloqueados:
                lbl.config(fg="#F87171")
            else:
                lbl.config(fg=SIDE_TXT if n in self.conectados else SIDE_TXT_2)
            if abs(lbl._y - i * ROW_H) > 0.5:
                mover_y(lbl, i * ROW_H, dur=320)
        self.lbl_online.config(text=f"{len(self.conectados)} en línea")
        if self.es_admin:
            self.moderacion.refrescar()

    def _pintar_fila(self, lbl):
        destino = SIDE_2 if lbl.nombre == self.sel else (SIDE_H if lbl.hover else SIDE)
        origen = lbl.cur_bg

        def paso(t):
            lbl.cur_bg = mezclar(origen, destino, t)
            lbl.config(bg=lbl.cur_bg)
        animar(lbl, 140, paso, clave="bg")

    def seleccionar(self, n):
        anterior, self.sel = self.sel, n
        for k in (anterior, n):
            if k in self.filas:
                self._pintar_fila(self.filas[k])

    def alternar_bloqueo(self, n=None):
        n = n or self.sel
        if not n:
            self.toast("Selecciona a alguien de la lista", SIDE_2)
            return
        if n in self.bloqueados:
            self.bloqueados.discard(n); self.toast(f"Desbloqueaste a {n}", SIDE_2)
        else:
            self.bloqueados.add(n); self.toast(f"Bloqueaste a {n}", SIDE_2)
        self.actualizar_usuarios()

    # ------------------------------------------------------------ protocolo con el servidor
    PATRON = re.compile(r"^\[(\d\d:\d\d):\d\d\] (.+?): (.*)$")

    def procesar(self, linea):
        if linea.startswith("@"):
            cmd, _, arg = linea.partition("\t")
            try:
                if cmd == "@MISION":
                    self.mision.actualizar(json.loads(arg))
                elif cmd == "@MISION_LINEA":
                    self.mision.mensaje(json.loads(arg))
                elif cmd == "@USERS":
                    actuales = {n for n in arg.split(",") if n}
                    self.conectados.clear(); self.conectados.update(actuales); self.vistos.update(actuales)
                    self.actualizar_usuarios()
                elif cmd == "@ADMINS":
                    self.admins = {n for n in arg.split(",") if n}
                    self.actualizar_usuarios()
                elif cmd == "@MUTED":
                    self.silenciados = {n for n in arg.split(",") if n}
                    if self.es_admin:
                        self.moderacion.refrescar()
                elif cmd == "@MET" and self.es_admin:
                    self.met = json.loads(arg)
                    v = self.ventana_met
                    if v is not None and v.winfo_exists():
                        v.actualizar(self.met)
                elif cmd == "@PREG":
                    self._pregunta(json.loads(arg))
                elif cmd == "@LIVE" and self.es_admin:
                    self.panel_adm.vista.en_vivo(json.loads(arg))
                elif cmd == "@RESULT":
                    self._resultado(json.loads(arg))
                elif cmd == "@RANK":
                    self.datos_ranking = json.loads(arg)
                    self.ranking.mostrar(self.datos_ranking, False)
                elif cmd == "@ERROR":
                    self.toast(arg, ROJO)
            except (ValueError, KeyError):
                pass
            return
        m = self.PATRON.match(linea)
        if m:
            hora, quien, texto = m.groups()
            if quien not in self.bloqueados:
                self.linea_chat(hora, quien, texto)
        else:                                          # avisos del servidor
            self.aviso(linea.strip("* ").strip())

    def _pregunta(self, d):
        if self.es_admin:
            self.panel_adm.al_lanzar(d)
            self.abrir_drawer(0)
        else:
            self.vista.mostrar(d)
            self.abrir_drawer(0)
            self.toast("Nueva pregunta de trivia", AZUL)
            self.pulsar()

    def _resultado(self, d):
        self.datos_ranking = d["ranking"]
        if self.es_admin:
            self.panel_adm.al_resultado(d)
        else:
            self.vista.resultado(d)
            if d["delta"].get(self.nombre):
                self.toast(f"+{d['delta'][self.nombre]} puntos", VERDE)
        self.ranking.mostrar(self.datos_ranking, self.drawer_abierto and self.pag.indice == len(self.tabs) - 1)

    def recibir(self):                 # hilo que ESCUCHA mensajes del servidor
        buffer = self.buffer_inicial
        while True:
            while "\n" in buffer:
                linea, buffer = buffer.split("\n", 1)
                self.cola.put(linea.rstrip("\r"))
            try:
                datos = self.s.recv(4096)
                if not datos:
                    break
                buffer += datos.decode(errors="replace")
            except OSError:
                break
        self.cola.put("*** Desconectado del servidor ***")

    def revisar_cola(self):
        try:
            while not self.cola.empty():
                try:
                    self.procesar(self.cola.get())
                except tk.TclError:
                    raise
                except Exception as e:                 # un mensaje raro no debe detener el chat
                    print("Error procesando mensaje:", repr(e))
            self.root.after(50, self.revisar_cola)
        except tk.TclError:
            pass

    def cerrar(self):
        try:
            if self.s:
                self.s.close()
        except OSError:
            pass
        self.root.destroy()


if __name__ == "__main__":
    App().root.mainloop()
