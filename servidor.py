from collections import deque
import csv
from datetime import date, timedelta
import hmac
from io import StringIO
import os
import secrets
from threading import Lock
from time import monotonic
from urllib.parse import urlsplit

from flask import Flask, Response, abort, redirect, render_template, request, session, url_for
import pymysql

import base_datos as db
from diagnostico import ErrorDiagnostico, datos_informe, evidencias
import hallazgos
import estadisticas
import detalle_tecnico
import importacion_nmap
import solicitudes
from informe_red import detalle_etapa, generar_html, observaciones_tcp, version_servicio
from inventario import estado_diagnostico, listar_activos
from panel_red import cargar_panel


def crear_app(origen):
    app = Flask(__name__)
    app.config.update(
        SECRET_KEY=secrets.token_bytes(32),
        SESSION_COOKIE_NAME="__Host-diagnostico",
        SESSION_COOKIE_SECURE=True,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Strict",
        SESSION_REFRESH_EACH_REQUEST=False,
        PERMANENT_SESSION_LIFETIME=timedelta(hours=4),
        MAX_CONTENT_LENGTH=8192,
        TRUSTED_HOSTS=[urlsplit(origen).hostname],
    )
    intentos = deque()
    candado = Lock()
    sesiones = {}
    duracion = app.config["PERMANENT_SESSION_LIFETIME"].total_seconds()

    def pagina(titulo, **datos):
        return render_template("portal.html", titulo=titulo, **datos)

    def permitir_intento():
        ahora = monotonic()
        with candado:
            while intentos and ahora - intentos[0] > 60:
                intentos.popleft()
            if len(intentos) >= 20:
                return False
            intentos.append(ahora)
        return True

    def usuario_activo():
        sid = session.get("sid")
        with candado:
            registro = sesiones.get(sid)
        if not registro or monotonic() >= registro[1]:
            session.pop("sid", None)
            return None
        actor = registro[0]
        with db.conectar(db.BASE_DATOS) as conexion, conexion.cursor() as cursor:
            cursor.execute("SELECT id,usuario,rol_id FROM usuarios WHERE id=%s AND activo=TRUE", (actor,))
            usuario = cursor.fetchone()
        if usuario is None:
            with candado:
                sesiones.pop(sid, None)
            session.clear()
        return usuario

    @app.before_request
    def validar_formulario():
        if request.endpoint == "importar_informe":
            request.max_content_length = importacion_nmap.LIMITE_XML + 65536
        if request.method == "POST":
            token = session.get("csrf")
            recibido = request.form.get("csrf", "")
            origen_formulario = request.headers.get("Origin")
            if origen_formulario is not None and origen_formulario != origen:
                abort(403, description="Abre el enlace HTTPS que muestra la consola del servidor y vuelve a ingresar.")
            if not token or not hmac.compare_digest(token.encode(), recibido.encode()):
                abort(403, description="El formulario ya no es válido. Abre de nuevo la pantalla de ingreso.")

    @app.after_request
    def proteger_respuesta(respuesta):
        respuesta.headers["Cache-Control"] = "no-store"
        respuesta.headers["X-Diagnostico-Portal"] = "1"
        respuesta.headers["X-Content-Type-Options"] = "nosniff"
        # Un formulario HTML con no-referrer puede enviar Origin: null.
        respuesta.headers["Referrer-Policy"] = "same-origin"
        respuesta.headers["Content-Security-Policy"] = (
            "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; "
            "base-uri 'none'; frame-ancestors 'none'"
        )
        return respuesta

    @app.errorhandler(403)
    def acceso_rechazado(error):
        return pagina("No se pudo validar la solicitud", mensaje=error.description, volver_ingreso=True), 403

    @app.errorhandler(pymysql.MySQLError)
    @app.errorhandler(OSError)
    def error_base(error):
        with candado:
            registro = sesiones.get(session.get("sid"))
        db.registrar_incidente("portal", registro[0] if registro else None, None, error)
        if isinstance(error, pymysql.MySQLError) and error.args[0] in (1142, 1143, 1146):
            return pagina("El portal necesita una actualización",
                          mensaje="En el servidor, ejecuta iniciar.cmd --preparar-portal "
                                  "y vuelve a iniciar el portal."), 503
        return pagina("Servicio temporalmente no disponible"), 503

    @app.errorhandler(413)
    def archivo_grande(error):
        return pagina("Archivo demasiado grande", mensaje="El máximo por informe XML es 2 MiB."), 413

    @app.errorhandler(db.ErrorGestion)
    @app.errorhandler(ErrorDiagnostico)
    def error_operacion(error):
        return pagina("No se pudo completar la operación", mensaje=str(error)), 400

    @app.route("/ingresar", methods=["GET", "POST"])
    def ingresar():
        session.setdefault("csrf", secrets.token_urlsafe(32))
        if request.method == "GET":
            if session.get("sid") and usuario_activo():
                return redirect(url_for("inicio"))
            session.setdefault("csrf", secrets.token_urlsafe(32))
            return pagina("Iniciar sesión", login=True)
        if not permitir_intento():
            return pagina("Iniciar sesión", login=True, mensaje="Espera un minuto antes de intentar de nuevo."), 429
        usuario = request.form.get("usuario", "").strip()
        clave = request.form.get("clave", "")
        cuenta = db.autenticar(usuario, clave) if 1 <= len(usuario) <= 64 and 1 <= len(clave) <= 256 else None
        if cuenta is None:
            return pagina("Iniciar sesión", login=True, mensaje="Usuario o contraseña incorrectos."), 401
        session.clear()
        sid = secrets.token_urlsafe(32)
        ahora = monotonic()
        with candado:
            for anterior, (_, vence) in tuple(sesiones.items()):
                if vence <= ahora:
                    del sesiones[anterior]
            sesiones[sid] = (cuenta[0], ahora + duracion)
        session.update(sid=sid, csrf=secrets.token_urlsafe(32))
        session.permanent = True
        return redirect(url_for("inicio"), code=303)

    @app.post("/salir")
    def salir():
        usuario = usuario_activo()
        with candado:
            sesiones.pop(session.get("sid"), None)
        session.clear()
        if usuario:
            db.registrar_evento(usuario[0], "cerrar_sesion_portal", usuario[0], "Cierre desde el portal")
        return redirect(url_for("ingresar"), code=303)

    @app.get("/")
    def inicio():
        usuario = usuario_activo()
        if usuario is None:
            return redirect(url_for("ingresar"))
        dispositivos, activos, diagnosticos, puertos, capturas = cargar_panel(usuario[0])
        if request.args.get("vista", "resumen") == "resumen":
            return vista_resumen(usuario, activos, diagnosticos)
        vista = request.args.get("vista", "dispositivos")
        mios = vista == "activos" and request.args.get("mios") == "1"
        inventario = ()
        if vista == "activos":
            inventario = [
                (f[1], f[2], f[11] or "Sin IPv4", f[4], f[6], f[5] or "Sin asignar",
                 "Vigente" if f[8] else "Inactivo", estado_diagnostico(f[10]))
                for f in listar_activos(usuario[0]) if not mios or f[9] == usuario[0]
            ]
        tablas = {
            "dispositivos": ("Dispositivos", ("IPv4", "Red", "MAC"), dispositivos),
            "activos": ("Inventario", ("Código", "Activo", "IPv4", "Dependencia", "Criticidad", "Responsable",
                                      "Vigencia", "Diagnóstico"), inventario),
            "diagnosticos": ("Diagnósticos", ("Escaneo", "IPv4", "Red", "Activo", "Inicio UTC", "Estado", "Puertos abiertos"),
                             diagnosticos),
            "puertos": ("Puertos abiertos del último diagnóstico con respuesta",
                        ("IPv4", "Red", "Puerto", "Protocolo", "Servicio", "Versión", "Escaneo", "Inicio UTC"),
                        [(*f[:5], version_servicio(f[5]), *f[6:]) for f in puertos]),
            "capturas": ("Wireshark", ("Captura", "Archivo", "Fecha", "Paquetes", "Bytes"), [f[:5] for f in capturas]),
        }
        if vista not in tablas:
            abort(404)
        titulo, columnas, filas = tablas[vista]
        filtro = request.args.get("q", "").strip()[:120]
        if filtro:
            filas = [f for f in filas if any(filtro.casefold() in str(celda).casefold() for celda in f)]
        cifras = ((len({(f[0], f[1]) for f in dispositivos}), "IP y subred"),
                  (len(activos), "Activos"), (len(diagnosticos), "Diagnósticos"), (len(puertos), "Puertos abiertos"))
        return pagina(titulo, usuario=usuario, vista=vista, columnas=columnas, filas=filas,
                      filtro=filtro, cifras=cifras, mios=mios)

    def vista_resumen(usuario, activos, diagnosticos):
        filtros = {f: request.args.get(f, "").strip() for f in ("activo", "estado", "desde", "hasta")}
        try:
            desde, hasta = (date.fromisoformat(filtros[f]) if filtros[f] else None for f in ("desde", "hasta"))
            if desde and hasta and desde > hasta:
                raise ValueError
        except ValueError:
            return pagina("Panel de diagnóstico", usuario=usuario,
                          mensaje="Revisa las fechas. La fecha inicial debe ser anterior o igual a la final."), 400
        filas = estadisticas.filtrar(diagnosticos, filtros["activo"], filtros["estado"], desde, hasta)
        inventario = [f for f in activos if not filtros["activo"] or f[0] == filtros["activo"]]
        metricas = estadisticas.calcular(filas, inventario)
        return pagina("Panel de diagnóstico", usuario=usuario, vista="resumen",
                      estadisticas=metricas, recientes=filas[:10], filtros=filtros,
                      codigos=[(f[0], f[1]) for f in activos],
                      resultados=sorted({f[5] for f in diagnosticos}))

    def id_formulario(campo):
        valor = request.form.get(campo, "")
        if len(valor) > 19 or not valor.isascii() or not valor.isdigit() or int(valor) < 1:
            raise db.ErrorGestion("Selecciona un registro válido.")
        return int(valor)

    @app.route("/importar-diagnostico", methods=["GET", "POST"])
    def importar_informe():
        usuario = usuario_activo()
        if usuario is None:
            return redirect(url_for("ingresar"))
        mensaje = None
        if request.method == "POST":
            try:
                archivo = request.files.get("archivo")
                if not archivo:
                    raise ErrorDiagnostico("Selecciona un archivo XML de Nmap.")
                informe_id = importacion_nmap.importar(usuario[0], id_formulario("alcance"), archivo)
            except (db.ErrorGestion, ErrorDiagnostico) as error:
                mensaje = str(error)
                db.registrar_incidente("importar_diagnostico", usuario[0], None, error)
            else:
                return redirect(url_for("informe", identificador=informe_id), code=303)
        return pagina("Importar diagnóstico", usuario=usuario, mostrar_importacion=True,
                      alcances=importacion_nmap.alcances(usuario[0]), mensaje=mensaje), 400 if mensaje else 200

    @app.route("/solicitudes", methods=["GET", "POST"])
    def peticiones():
        usuario = usuario_activo()
        if usuario is None:
            return redirect(url_for("ingresar"))
        administrador = usuario[2] == db.ADMINISTRADOR
        mensaje = None
        if request.method == "POST":
            accion = request.form.get("accion", "")
            try:
                if accion == "solicitar":
                    solicitudes.crear(usuario[0], id_formulario("activo"), request.form.get("motivo", ""))
                elif administrador:
                    alcance = id_formulario("alcance") if accion == "aprobar" else None
                    escaneo = id_formulario("escaneo") if accion == "vincular" else None
                    solicitudes.revisar(usuario[0], id_formulario("solicitud"), accion,
                                       request.form.get("decision", ""), alcance, escaneo)
                else:
                    abort(403)
            except db.ErrorGestion as error:
                db.registrar_incidente("solicitudes_portal", usuario[0], None, error)
                mensaje = str(error)
            else:
                return redirect(url_for("peticiones"), code=303)
        estado = request.args.get("estado")
        filas, alcances, informes = solicitudes.listar(usuario[0], administrador, estado or None)
        activos = [a for a in listar_activos(usuario[0]) if a[8]]
        return pagina("Solicitudes de diagnóstico", usuario=usuario, mostrar_solicitudes=True,
                      administrador=administrador, solicitudes=filas, activos=activos, alcances=alcances,
                      informes=informes, estados=solicitudes.ESTADOS, estado_filtro=estado,
                      mensaje=mensaje), 400 if mensaje else 200

    @app.route("/hallazgos", methods=["GET", "POST"])
    def findings():
        usuario = usuario_activo()
        if usuario is None:
            return redirect(url_for("ingresar"))
        campos = ("activo", "titulo", "cve", "cvss", "evidencia", "estado", "manual", "motivo")
        if request.method == "POST":
            valores = [request.form.get(campo, "") for campo in campos]
            identificador = request.form.get("id", "")
            if not valores[0].isascii() or not valores[0].isdigit() or len(valores[0]) > 10:
                abort(400)
            if identificador and (not identificador.isascii() or not identificador.isdigit() or len(identificador) > 10):
                abort(400)
            try:
                hallazgos.guardar(usuario[0], int(identificador) if identificador else None,
                                 int(valores[0]), *valores[1:])
            except db.ErrorGestion as error:
                selec = (identificador, *valores)
                return vista_hallazgos(usuario, selec=selec, mensaje=str(error)), 400
            return redirect(url_for("findings"), code=303)
        return vista_hallazgos(usuario, editar=request.args.get("editar"))

    def vista_hallazgos(usuario, editar=None, selec=None, mensaje=None):
        filas = hallazgos.listar(usuario[0])
        if editar is not None:
            hallazgo = next((fila for fila in filas if str(fila[0]) == editar), None)
            if hallazgo is None:
                abort(404)
            selec = hallazgo[:9]
        return pagina("Hallazgos", usuario=usuario, hallazgos=filas, mostrar_hallazgos=True,
                      clasificar=hallazgos.clasificar, activos=listar_activos(usuario[0]),
                      estados=hallazgos.ESTADOS, severidades=hallazgos.SEVERIDADES,
                      selec=selec or ("", "", "", "", "", "", "Pendiente", "", ""), mensaje=mensaje)

    @app.get("/informe/<int:identificador>")
    def informe(identificador):
        usuario = usuario_activo()
        if usuario is None:
            return redirect(url_for("ingresar"))
        datos = datos_informe(usuario[0], identificador)
        db.registrar_evento(usuario[0], "consultar_informe_portal", identificador, "Consulta desde el portal")
        equipo, etapas, puertos = datos
        protocolo = request.args.get("protocolo", "")
        estado = request.args.get("estado", "")
        buscar = request.args.get("q", "").strip()[:120]
        filas = filas_analisis(puertos, protocolo, estado, buscar)
        return pagina(
            f"Análisis del diagnóstico #{identificador}", usuario=usuario, analizar=True,
            identificador=identificador, equipo=equipo, filas_puertos=filas,
            etapas=[(etapa, resultado, detalle_etapa(etapa, resultado, detalle))
                    for etapa, resultado, detalle in etapas],
            protocolo=protocolo, estado_puerto=estado, buscar=buscar,
            abiertos=sum(fila[2] == "open" for fila in filas),
            indeterminados=sum(fila[2] == "open|filtered" for fila in filas),
        )

    @app.get("/informe/<int:identificador>/exportar/<formato>")
    def exportar_informe(identificador, formato):
        usuario = usuario_activo()
        if usuario is None:
            return redirect(url_for("ingresar"))
        if formato == "zip":
            contenido = evidencias(usuario[0], identificador)
            tipo = "application/zip"
        elif formato in ("html", "csv"):
            datos = datos_informe(usuario[0], identificador)
            if formato == "html":
                contenido = generar_html(identificador, datos)
                tipo = "text/html"
            else:
                filas = filas_analisis(datos[2], request.args.get("protocolo", ""), request.args.get("estado", ""),
                                      request.args.get("q", "").strip()[:120])
                contenido = exportar_csv(filas)
                tipo = "text/csv; charset=utf-8"
        else:
            abort(404)
        db.registrar_evento(usuario[0], "exportar_diagnostico_portal", identificador, formato.upper())
        return Response(contenido, content_type=tipo, headers={
            "Content-Disposition": f'attachment; filename="diagnostico-{identificador}.{formato}"',
        })

    @app.get("/informe/<int:identificador>/detalle")
    def evidencia_tecnica(identificador):
        usuario = usuario_activo()
        if usuario is None:
            return redirect(url_for("ingresar"))
        evidencia = detalle_tecnico.consultar(usuario[0], identificador)
        db.registrar_evento(usuario[0], "consultar_detalle_portal", identificador, "Detalle técnico")
        return pagina(f"Detalle técnico del diagnóstico #{identificador}", usuario=usuario,
                      detalle_diagnostico=evidencia, datos_etapa=detalle_tecnico.datos_etapa)

    return app


def filas_analisis(puertos, protocolo, estado, buscar):
    filas = []
    for puerto, transporte, servicio, detalles, estado_puerto in puertos:
        if (protocolo and protocolo != transporte) or (estado and estado != estado_puerto):
            continue
        version = version_servicio(detalles)
        if buscar and not any(buscar.casefold() in str(valor).casefold()
                              for valor in (puerto, transporte, servicio, version)):
            continue
        filas.append((puerto, transporte.upper(), estado_puerto, servicio or "Sin identificar", version,
                      observaciones_tcp(detalles)))
    return filas


def exportar_csv(filas):
    def celda(valor):
        texto = str(valor)
        return "'" + texto if texto.lstrip().startswith(("=", "+", "-", "@")) else texto

    with StringIO(newline="") as archivo:
        escritor = csv.writer(archivo)
        escritor.writerow(("Puerto", "Protocolo", "Estado", "Servicio", "Producto y versión", "Comparación TCP"))
        escritor.writerows([celda(valor) for valor in fila] for fila in filas)
        return archivo.getvalue().encode("utf-8-sig")


def principal():
    from waitress import serve

    origen = os.getenv("DIAGNOSTICO_PORTAL_ORIGEN", "").rstrip("/")
    url = urlsplit(origen)
    if url.scheme != "https" or not url.hostname or url.path or url.query or url.fragment or url.username:
        raise SystemExit("Define DIAGNOSTICO_PORTAL_ORIGEN con la URL HTTPS del portal.")
    if os.getenv("DIAGNOSTICO_DB_HOST", "127.0.0.1") not in ("127.0.0.1", "localhost", "::1"):
        raise SystemExit("El portal requiere una base de datos en este equipo.")
    if os.getenv("DIAGNOSTICO_DB_USER", "root").lower() == "root" or not os.getenv("DIAGNOSTICO_DB_PASSWORD"):
        raise SystemExit("Configura una cuenta local de MariaDB para el portal con contraseña y permisos limitados.")
    try:
        with db.conectar(db.BASE_DATOS) as conexion, conexion.cursor() as cursor:
            cursor.execute("SELECT 1 FROM usuarios WHERE activo=TRUE AND rol_id=%s LIMIT 1", (db.ADMINISTRADOR,))
            if cursor.fetchone() is None:
                raise SystemExit("Configura el administrador local antes de iniciar el portal.")
    except pymysql.MySQLError as error:
        db.registrar_incidente("inicio_portal", None, None, error)
        if error.args[0] in (1044, 1045):
            raise SystemExit("MariaDB rechazó la cuenta del portal. Desde la consola del servidor, "
                             "ejecuta iniciar.cmd --restablecer-clave-portal y vuelve a intentar.") from None
        raise SystemExit(f"No se pudo abrir MariaDB (código {error.args[0]}). Revisa XAMPP.") from None
    print(f"Portal previsto en {origen}. Escuchando localmente en 127.0.0.1:8080.")
    serve(crear_app(origen), host="127.0.0.1", port=8080,
          max_request_body_size=importacion_nmap.LIMITE_XML + 65536, threads=4)


if __name__ == "__main__":
    principal()
