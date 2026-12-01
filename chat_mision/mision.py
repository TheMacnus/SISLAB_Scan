"""Partida guiada con votacion simultanea y canales por equipo."""
import json
import queue
import threading
import time

EQUIPOS = ("Aurora", "Pulso")
RONDAS = {
    "inicio": ("La estación perdió contacto. ¿Cómo recuperamos la señal?",
               ("Reparar la antena", "Activar el repetidor", "Enviar un dron"),
               ("El mástil sigue en pie, pero el motor no responde.",
                "El repetidor tiene energía. Hay interferencia hacia el este.")),
    "antena": ("La antena vuelve a girar. ¿Dónde buscamos la señal?",
               ("Barrido al oeste", "Barrido al este"),
               ("El registro marca una señal débil al oeste.", "El este sigue saturado.")),
    "repetidor": ("El repetidor está listo. ¿Qué ruta usamos?",
                   ("Canal del valle", "Canal de la cresta"),
                   ("La cresta tiene línea de vista.", "El valle bloquea el enlace directo.")),
    "dron": ("El dron está en el aire. ¿A qué altura lo enviamos?",
             ("Sobre la niebla", "A ras del suelo"),
             ("La niebla cubre las laderas.", "La baliza aparece por encima de la niebla.")),
}
RUTAS = ("antena", "repetidor", "dron")
SOLUCIONES = {"antena": 0, "repetidor": 1, "dron": 0}


class Mision:
    def __init__(self, conexiones, enviar):
        self.conexiones = conexiones
        self.enviar = enviar
        self.lock = threading.Lock()
        self.salida = queue.Queue()
        self.equipos = {}
        self.votos = {}
        self.ronda = None
        self.numero = 0
        self.fase = "espera"
        self.resumen = ""
        threading.Thread(target=self.despachar, daemon=True).start()

    def despachar(self):
        while True:
            conn, comando, datos = self.salida.get()
            self.enviar(conn, f"{comando}\t{json.dumps(datos)}")

    def equipo(self, nombre):
        if nombre not in self.equipos:
            self.equipos[nombre] = min(
                range(len(EQUIPOS)), key=lambda i: list(self.equipos.values()).count(i)
            )
        return self.equipos[nombre]

    def estado(self, conn, nombre, admin):
        equipo = None if admin or self.ronda is None else self.equipo(nombre)
        pregunta, opciones, pistas = RONDAS.get(self.ronda, ("", (), ()))
        self.salida.put((conn, "@MISION", {
            "id": self.numero, "fase": self.fase, "pregunta": pregunta,
            "opciones": opciones, "equipo": EQUIPOS[equipo] if equipo is not None else "",
            "pista": pistas[equipo] if equipo is not None else "",
            "voto": None if admin else self.votos.get(nombre), "total": len(self.votos),
            "restante": max(0, self.limite - time.monotonic()) if self.fase == "abierta" else 0,
            "resumen": self.resumen,
        }))

    def publicar(self):
        for conn, nombre, admin in self.conexiones():
            self.estado(conn, nombre, admin)

    def abrir(self, ronda):
        self.numero += 1
        self.ronda = ronda
        self.votos.clear()
        self.fase = "abierta"
        self.limite = time.monotonic() + 45
        timer = threading.Timer(45, self.cerrar, args=(self.numero,))
        timer.daemon = True
        timer.start()
        self.publicar()

    def cerrar(self, numero):
        with self.lock:
            if self.fase == "abierta" and self.numero == numero:
                self.resolver()

    def resolver(self):
        opciones = RONDAS[self.ronda][1]
        conteos = [list(self.votos.values()).count(i) for i in range(len(opciones))]
        ganador = conteos.index(max(conteos))
        votos = " · ".join(f"{opcion}: {n}" for opcion, n in zip(opciones, conteos))
        regla = ""
        if not self.votos:
            regla = " Sin votos: se eligió la primera opción."
        elif conteos.count(max(conteos)) > 1:
            regla = " Empate: se eligió la primera opción empatada."
        self.resumen = f"{votos}\nDecisión: {opciones[ganador]}.{regla}"
        if self.ronda == "inicio":
            self.siguiente = RUTAS[ganador]
            self.fase = "pausa"
        else:
            resultado = "¡Señal recuperada!" if ganador == SOLUCIONES[self.ronda] else "La estación sigue sin señal."
            self.resumen += "\n" + resultado
            self.fase = "fin"
        self.publicar()

    def comando(self, conn, nombre, admin, silenciado, cmd, arg):
        if cmd not in {"@MISION_VER", "@MISION_INICIAR", "@MISION_SIGUIENTE",
                       "@MISION_VOTAR", "@MISION_CHAT"}:
            return False
        with self.lock:
            if cmd == "@MISION_VER":
                self.estado(conn, nombre, admin)
            elif cmd == "@MISION_INICIAR" and admin and self.fase in {"espera", "fin"}:
                self.equipos.clear()
                self.resumen = ""
                self.abrir("inicio")
            elif cmd == "@MISION_SIGUIENTE" and admin and self.fase == "pausa":
                self.abrir(self.siguiente)
            elif cmd == "@MISION_VOTAR" and not admin and self.fase == "abierta":
                try:
                    ronda, opcion = map(int, arg.split(","))
                except ValueError:
                    return True
                if time.monotonic() >= self.limite:
                    self.resolver()
                elif ronda == self.numero and nombre not in self.votos and 0 <= opcion < len(RONDAS[self.ronda][1]):
                    self.votos[nombre] = opcion
                    self.publicar()
            elif cmd == "@MISION_CHAT" and not admin and not silenciado and self.fase in {"abierta", "pausa"}:
                mensaje = arg.strip()[:500]
                if mensaje:
                    equipo = self.equipo(nombre)
                    for destino, otro, moderador in self.conexiones():
                        if not moderador and self.equipo(otro) == equipo:
                            self.salida.put((destino, "@MISION_LINEA", {"id": self.numero, "nombre": nombre, "texto": mensaje}))
        return True
