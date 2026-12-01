import socket, threading, json, time, os
from datetime import datetime
from mision import Mision

# Clave que el administrador escribe en el login del cliente.
# Cámbiala aquí o con la variable de entorno CHAT_ADMIN_CLAVE.
ADMIN_CLAVE = os.environ.get("CHAT_ADMIN_CLAVE")
HOST, PORT = "0.0.0.0", int(os.environ.get("CHAT_PUERTO", 8000))

clientes = {}                      # conexión -> nombre de usuario
admins = set()                     # conexiones con rol de administrador
silenciados = set()                # nombres silenciados por el admin
desconectados = []                 # historial de usuarios que salieron
puntajes = {}                      # nombre -> puntos acumulados en la trivia
candados = {}                      # conexión -> lock de envío (evita mezclar líneas)
pregunta = None                    # pregunta activa (o None)
contador_preguntas = 0
GRUPOS = ("H", "M", "N")           # género: Hombre, Mujer, No indicado
NOMBRES_G = {"H": "hombre", "M": "mujer", "N": "sin indicar"}
generos = {}                       # nombre -> "H" | "M" | "N" (se conserva aunque el usuario salga)
historial = []                     # una entrada por pregunta lanzada (los mismos dicts que usa la trivia)
tema = None                        # última pregunta lanzada: a ella se atribuyen los mensajes del chat
met_pendiente = False              # evita saturar a los admins con actualizaciones de métricas
lock = threading.RLock()           # protege todas las estructuras compartidas


def hora():
    return datetime.now().strftime("%H:%M:%S")


def enviar(conn, mensaje):
    lk = candados.get(conn)
    try:
        if lk:
            with lk:
                conn.sendall((mensaje + "\n").encode())
        else:
            conn.sendall((mensaje + "\n").encode())
    except OSError:
        pass                       # si un cliente cayó, se limpia en su propio hilo


def difundir(mensaje, origen=None, solo_admin=False, sin_admin=False):
    """Envía a todos menos al origen. solo_admin / sin_admin filtran por rol."""
    with lock:
        destinos = [c for c in clientes
                    if c is not origen
                    and (not solo_admin or c in admins)
                    and not (sin_admin and c in admins)]
    for c in destinos:
        enviar(c, mensaje)


def conexiones_mision():
    with lock:
        return [(conn, nombre, conn in admins) for conn, nombre in clientes.items()]


mision = Mision(conexiones_mision, enviar)


def participantes():
    """Cantidad de usuarios que pueden responder (todos menos admins). Llamar con lock."""
    return sum(1 for c in clientes if c not in admins)


def ranking():
    with lock:
        for c, n in clientes.items():
            if c not in admins:
                puntajes.setdefault(n, 0)
        return sorted(puntajes.items(), key=lambda x: (-x[1], x[0].lower()))


def difundir_usuarios():
    with lock:
        nombres = list(clientes.values())
        nombres_admin = [clientes[c] for c in admins if c in clientes]
        mudos = sorted(silenciados)
    difundir("@USERS\t" + ",".join(nombres))
    difundir("@ADMINS\t" + ",".join(nombres_admin))
    difundir("@MUTED\t" + ",".join(mudos), solo_admin=True)


def mostrar_estado():
    with lock:
        conectados = list(clientes.values())
        salieron = list(desconectados)
    print(f"    Conectados ({len(conectados)}): {', '.join(conectados) or '—'}")
    print(f"    Desconectados ({len(salieron)}): {', '.join(salieron) or '—'}")


# ---------------- Métricas ----------------
def genero_de(nombre):
    return generos.get(nombre, "N")


def contar_g(p):
    """Respuestas por opción separadas por género: {"H": [a, b, c, d], "M": [...], "N": [...]}"""
    g = {k: [0, 0, 0, 0] for k in GRUPOS}
    for nombre, (idx, _) in p["resp"].items():
        g[genero_de(nombre)][idx] += 1
    return g


def metricas_pregunta(p):
    """Datos crudos de una pregunta, por grupo. El cliente calcula con ellos porcentajes e índices.
    Llamar con lock."""
    grupos = {k: {"total": 0, "resp": 0, "ok": 0, "tsum": 0.0, "msgs": 0, "words": 0, "counts": [0, 0, 0, 0]}
              for k in GRUPOS}
    for nombre in p["presentes"]:                       # quiénes podían responder
        grupos[genero_de(nombre)]["total"] += 1
    for nombre, (idx, seg) in p["resp"].items():        # quiénes respondieron, qué y en cuánto tiempo
        g = grupos[genero_de(nombre)]
        g["resp"] += 1
        g["ok"] += 1 if idx == p["ok"] else 0
        g["tsum"] += seg
        g["counts"][idx] += 1
    for nombre, (n, w) in p["msgs"].items():            # mensajes y palabras escritas sobre este tema
        g = grupos[genero_de(nombre)]
        g["msgs"] += n
        g["words"] += w
    for g in grupos.values():
        g["tsum"] = round(g["tsum"], 2)
    return {"id": p["id"], "q": p["q"], "t": p["t"], "ok": p["ok"], "activa": p is pregunta, "g": grupos}


def enviar_metricas():
    global met_pendiente
    with lock:
        met_pendiente = False
        datos = {"temas": [metricas_pregunta(p) for p in historial],
                 "personas": {k: sum(1 for v in generos.values() if v == k) for k in GRUPOS}}
    difundir("@MET\t" + json.dumps(datos), solo_admin=True)


def programar_metricas():
    """Agrupa los cambios: como mucho una actualización por segundo hacia los administradores."""
    global met_pendiente
    with lock:
        if met_pendiente:
            return
        met_pendiente = True
    t = threading.Timer(1.0, enviar_metricas)
    t.daemon = True
    t.start()


def registrar_mensaje(nombre, texto):
    """Cuenta el mensaje (y sus palabras) para la última pregunta lanzada. Los admins no cuentan."""
    with lock:
        if tema is None:
            return
        m = tema["msgs"].setdefault(nombre, [0, 0])
        m[0] += 1
        m[1] += len(texto.split())
    programar_metricas()


def reiniciar_metricas():
    global tema
    with lock:
        historial[:] = [pregunta] if pregunta else []   # la pregunta en curso, si la hay, se conserva
        tema = pregunta
    enviar_metricas()


# ---------------- Trivia ----------------
def contar(p):
    conteo = [0, 0, 0, 0]
    for idx, _ in p["resp"].values():
        conteo[idx] += 1
    return conteo


def lanzar_pregunta(conn, arg):
    global pregunta, contador_preguntas, tema
    try:
        d = json.loads(arg)
        q = str(d["q"]).strip()
        opts = [str(o).strip() for o in d["opts"]]
        ok = int(d["ok"])
        t = max(5, min(120, int(d["t"])))
        if not q or len(opts) != 4 or not all(opts) or not 0 <= ok <= 3:
            raise ValueError
    except (ValueError, KeyError, TypeError):
        enviar(conn, "@ERROR\tPregunta inválida")
        return
    with lock:
        if pregunta is not None:
            enviar(conn, "@ERROR\tYa hay una pregunta activa")
            return
        contador_preguntas += 1
        p = {"id": contador_preguntas, "q": q, "opts": opts, "ok": ok, "t": t,
             "inicio": time.time(), "resp": {},
             "presentes": {n for c, n in clientes.items() if c not in admins},   # quiénes pueden responder
             "msgs": {}}                                                          # nombre -> [mensajes, palabras]
        p["timer"] = threading.Timer(t, revelar, args=(p["id"],))
        p["timer"].daemon = True
        pregunta = p
        tema = p
        historial.append(p)
        p["timer"].start()
        total = participantes()
    base = {"id": p["id"], "n": p["id"], "q": q, "opts": opts, "t": t, "total": total}
    difundir("@PREG\t" + json.dumps(base), sin_admin=True)
    difundir("@PREG\t" + json.dumps(dict(base, ok=ok)), solo_admin=True)
    print(f"[{hora()}] [?] Pregunta {p['id']}: {q} ({t} s)")
    programar_metricas()


def registrar_respuesta(conn, nombre, arg):
    try:
        idx = int(arg)
    except ValueError:
        return
    if not 0 <= idx <= 3:
        return
    with lock:
        p = pregunta
        if p is None or conn in admins or nombre in p["resp"]:
            return
        transcurrido = time.time() - p["inicio"]
        if transcurrido > p["t"] + 1:
            return
        p["resp"][nombre] = (idx, transcurrido)
        conteo, n, total, pid = contar(p), len(p["resp"]), participantes(), p["id"]
        gc = contar_g(p)
    enviar(conn, f"@ACK\t{idx}")
    difundir("@LIVE\t" + json.dumps({"counts": conteo, "n": n, "total": total, "gc": gc}), solo_admin=True)
    programar_metricas()
    if total > 0 and n >= total:   # ya respondieron todos: se revela sin esperar
        revelar(pid)


def revelar(pid):
    global pregunta
    with lock:
        p = pregunta
        if p is None or p["id"] != pid:
            return
        pregunta = None
        p["timer"].cancel()
        conteo, gc = contar(p), contar_g(p)
        delta, resp = {}, {}
        for nombre, (idx, seg) in p["resp"].items():
            pts = 100 + round(100 * max(0.0, 1 - seg / p["t"])) if idx == p["ok"] else 0
            delta[nombre] = pts
            resp[nombre] = idx
            puntajes[nombre] = puntajes.get(nombre, 0) + pts
    datos = {"ok": p["ok"], "counts": conteo, "total": len(resp),
             "delta": delta, "resp": resp, "ranking": ranking()}
    difundir("@RESULT\t" + json.dumps(datos), sin_admin=True)
    difundir("@RESULT\t" + json.dumps(dict(datos, gc=gc)), solo_admin=True)   # el admin ve además el desglose por género
    enviar_metricas()
    print(f"[{hora()}] [!] Pregunta {pid} revelada: respondieron {len(resp)}, acertaron {conteo[p['ok']]}")


# ---------------- Moderación ----------------
def expulsar(nombre):
    with lock:
        objetivo = next((c for c, n in clientes.items() if n == nombre and c not in admins), None)
    if objetivo is None:
        return
    enviar(objetivo, "*** El administrador te ha expulsado del chat ***")
    try:
        objetivo.shutdown(socket.SHUT_RDWR)   # el hilo del usuario termina y limpia
    except OSError:
        pass


def alternar_silencio(nombre):
    with lock:
        objetivo = next((c for c, n in clientes.items() if n == nombre and c not in admins), None)
        if objetivo is None:
            return
        if nombre in silenciados:
            silenciados.discard(nombre); ahora = False
        else:
            silenciados.add(nombre); ahora = True
    enviar(objetivo, "*** El administrador te ha silenciado ***" if ahora
           else "*** Ya puedes escribir de nuevo ***")
    difundir_usuarios()


def manejar_comando(conn, nombre, cmd, arg):
    """True si era un comando (aunque se ignore); False si es texto normal."""
    with lock:
        admin, silenciado = conn in admins, nombre in silenciados
    if mision.comando(conn, nombre, admin, silenciado, cmd, arg):
        return True
    if cmd == "@RESP":
        registrar_respuesta(conn, nombre, arg)
        return True
    if cmd in ("@PREG", "@REVELAR", "@KICK", "@MUTE", "@RESETRANK", "@RESETMET"):
        if conn not in admins:
            return True
        if cmd == "@PREG":
            lanzar_pregunta(conn, arg)
        elif cmd == "@REVELAR":
            with lock:
                pid = pregunta["id"] if pregunta else None
            if pid:
                revelar(pid)
        elif cmd == "@KICK":
            expulsar(arg.strip())
        elif cmd == "@MUTE":
            alternar_silencio(arg.strip())
        elif cmd == "@RESETRANK":
            with lock:
                puntajes.clear()
            difundir("@RANK\t" + json.dumps(ranking()))
        elif cmd == "@RESETMET":
            reiniciar_metricas()
        return True
    return False


# ---------------- Atención de cada cliente ----------------
def atender(conn, addr):
    nombre, registrado, es_admin, genero = None, False, False, "N"
    lector = conn.makefile("r", encoding="utf-8", errors="replace")
    try:
        primera = lector.readline().rstrip("\r\n")
        if primera.startswith("@ADMIN\t"):
            partes = primera.split("\t")
            clave = partes[2] if len(partes) > 2 else ""
            nombre = partes[1] if len(partes) > 1 else ""
            if not ADMIN_CLAVE or clave != ADMIN_CLAVE:
                enviar(conn, "@ERROR\tClave de administrador incorrecta")
                return
            es_admin = True
        elif primera.startswith("@USER\t"):                   # "@USER<TAB>nombre<TAB>H|M|N"
            partes = primera.split("\t")
            nombre = partes[1] if len(partes) > 1 else ""
            g = partes[2].strip().upper() if len(partes) > 2 else "N"
            genero = g if g in GRUPOS else "N"
        else:
            nombre = primera
        nombre = nombre.replace(",", " ").replace("\t", " ").strip() or f"Anónimo-{addr[1]}"

        with lock:
            if nombre in clientes.values():
                duplicado = True
            else:
                duplicado = False
                enviar(conn, "@ROL\t" + ("ADMIN" if es_admin else "USER"))
                clientes[conn] = nombre
                candados[conn] = threading.Lock()
                if es_admin:
                    admins.add(conn)
                else:
                    generos[nombre] = genero
                    if pregunta is not None:                   # si llega con una pregunta en curso, también cuenta
                        pregunta["presentes"].add(nombre)
                registrado = True
        if duplicado:
            enviar(conn, "@ERROR\tEse nombre ya está en uso")
            return

        rol = "administrador" if es_admin else f"usuario, {NOMBRES_G[genero]}"
        print(f"[{hora()}] [+] {nombre} ({rol}) entró desde {addr[0]}:{addr[1]}")
        mostrar_estado()

        enviar(conn, f"*** Bienvenido al chat, {nombre} ***")
        difundir(f"*** {nombre} se ha unido al chat ***", conn)
        difundir_usuarios()
        enviar(conn, "@RANK\t" + json.dumps(ranking()))
        programar_metricas()

        with lock:                 # si hay pregunta en curso, el que llega se une con el tiempo restante
            p = pregunta
            restante = int(p["t"] - (time.time() - p["inicio"]) + 0.5) if p else 0
            total = participantes()
        if p and restante >= 2:
            base = {"id": p["id"], "n": p["id"], "q": p["q"], "opts": p["opts"], "t": restante, "total": total}
            if es_admin:
                base["ok"] = p["ok"]
            enviar(conn, "@PREG\t" + json.dumps(base))

        for linea in lector:       # un mensaje por línea
            texto = linea.rstrip("\r\n")
            if not texto:
                continue
            cmd, sep, arg = texto.partition("\t")
            if sep and cmd.startswith("@") and manejar_comando(conn, nombre, cmd, arg):
                continue
            if nombre in silenciados:
                enviar(conn, "*** El administrador te ha silenciado ***")
                continue
            if not es_admin:
                registrar_mensaje(nombre, texto)
            difundir(f"[{hora()}] {nombre}: {texto}", conn)
    except (ConnectionResetError, ConnectionAbortedError, OSError):
        pass                       # cierre brusco del cliente: no se muestra error
    finally:
        pid_listo = None
        if registrado:
            with lock:
                clientes.pop(conn, None)
                admins.discard(conn)
                candados.pop(conn, None)
                desconectados.append(nombre)
                p, total = pregunta, participantes()
                if p and total > 0 and len(p["resp"]) >= total:
                    pid_listo = p["id"]    # el que faltaba por responder se fue
        try:
            conn.close()
        except OSError:
            pass
        if registrado:
            print(f"[{hora()}] [-] {nombre} salió")
            mostrar_estado()
            difundir(f"*** {nombre} ha salido del chat ***")
            difundir_usuarios()
            if pid_listo:
                revelar(pid_listo)


with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind((HOST, PORT)); s.listen()
    print(f"Servidor de chat en el puerto {PORT} (Ctrl+C para detener)")
    try:
        while True:
            conn, addr = s.accept()
            threading.Thread(target=atender, args=(conn, addr), daemon=True).start()
    except KeyboardInterrupt:
        print("\nServidor detenido.")
