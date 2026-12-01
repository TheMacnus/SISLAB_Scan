from contextlib import contextmanager
from datetime import datetime, date, timedelta, timezone
from ipaddress import IPv4Address, IPv4Network
import json
from uuid import uuid4

import base_datos as db


TECNICAS = (
    "Nmap y PTR", "Nessus sin credenciales", "Nessus autenticado de solo lectura",
    "Greenbone sin credenciales", "OWASP ZAP DAST", "Wireshark",
)
TIPOS = ("Servidor administrativo", "Q10", "Correo institucional", "Aplicación web",
         "Equipo de red", "Estación de trabajo", "Otro")
CRITICIDADES = ("Alta", "Media", "Baja")


def hoy():
    return datetime.now(timezone(timedelta(hours=-5))).date()


@contextmanager
def consulta(actor):
    with db.conectar(db.BASE_DATOS) as conexion, conexion.cursor() as cursor:
        cursor.execute("SELECT 1 FROM usuarios WHERE id = %s AND activo = TRUE", (actor,))
        if cursor.fetchone() is None:
            raise db.ErrorGestion("Tu cuenta ya no está activa.")
        yield cursor


def listar_activos(actor):
    with consulta(actor) as cursor:
        cursor.execute(
            "SELECT a.id,a.codigo,a.nombre,a.tipo,a.dependencia,COALESCE(u.usuario,a.responsable),"
            "a.criticidad,a.referencia,a.activo,a.responsable_id,"
            "(SELECT e.resultado FROM alcances_activo r "
            "JOIN escaneos_activo v ON v.alcance_id=r.id JOIN escaneos e ON e.id=v.escaneo_id "
            "WHERE r.activo_id=a.id AND (EXISTS (SELECT 1 FROM etapas_escaneo t "
            "WHERE t.escaneo_id=e.id AND t.etapa IN ('TCP','TCP SYN','UDP','Importado')) "
            "OR (LENGTH(e.xml_nmap)>0 AND NOT EXISTS (SELECT 1 FROM etapas_escaneo t WHERE t.escaneo_id=e.id))) "
            "ORDER BY e.iniciado_en DESC,e.id DESC LIMIT 1),a.ipv4 "
            "FROM activos a LEFT JOIN usuarios u ON u.id=a.responsable_id ORDER BY a.codigo"
        )
        return cursor.fetchall()


def texto(valor, limite, campo, obligatorio=True):
    valor = valor.strip()
    if len(valor) > limite or (obligatorio and not valor):
        raise db.ErrorGestion(f"Revisa {campo}. Se admiten hasta {limite} caracteres.")
    return valor


def estado_diagnostico(resultado):
    if not resultado:
        return "Pendiente"
    if resultado in ("Completado", "Importado · Respondió"):
        return "Diagnosticado"
    if resultado.endswith("Sin respuesta"):
        return "Sin respuesta"
    return "Parcial"


def usuarios_responsables(actor):
    with consulta(actor) as cursor:
        cursor.execute("SELECT id,usuario FROM usuarios WHERE activo=TRUE ORDER BY usuario")
        return cursor.fetchall()


def guardar_activo(actor, identificador, nombre, tipo, dependencia, responsable,
                   criticidad, referencia, activo=True, responsable_id=None, ipv4=""):
    with db.gestion(actor, "guardar_activo", identificador) as cursor:
        if tipo not in TIPOS or criticidad not in CRITICIDADES:
            raise db.ErrorGestion("Selecciona un tipo y un nivel de criticidad.")
        if responsable_id is not None:
            cursor.execute("SELECT usuario FROM usuarios WHERE id=%s AND activo=TRUE", (responsable_id,))
            asignado = cursor.fetchone()
            if asignado is None:
                raise db.ErrorGestion("Selecciona un usuario responsable activo.")
            responsable = asignado[0]
        try:
            direccion = str(IPv4Address(ipv4.strip())) if ipv4.strip() else None
        except ValueError as error:
            raise db.ErrorGestion("Escribe una dirección IPv4 válida.") from error
        if identificador is None and direccion is None:
            raise db.ErrorGestion("Escribe la IPv4 del activo.")
        datos = (texto(nombre, 120, "el nombre"), tipo,
                 texto(dependencia, 120, "la dependencia"), texto(responsable, 120, "el responsable", False),
                 criticidad, texto(referencia, 255, "la referencia", False), bool(activo), responsable_id, direccion)
        anterior = None
        if identificador is None:
            cursor.execute(
                "INSERT INTO activos (codigo,nombre,tipo,dependencia,responsable,criticidad,referencia,activo,responsable_id,ipv4) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)", (uuid4().hex, *datos),
            )
            identificador = cursor.lastrowid
            codigo = f"ACT-{identificador:06d}"
            cursor.execute("SELECT 1 FROM activos WHERE codigo=%s", (codigo,))
            if cursor.fetchone():
                codigo = f"ACT-ID-{identificador:06d}-{uuid4().hex[:6]}"
            cursor.execute("UPDATE activos SET codigo=%s WHERE id=%s", (codigo, identificador))
        else:
            cursor.execute(
                "SELECT codigo,nombre,tipo,dependencia,responsable,criticidad,referencia,activo,responsable_id,ipv4 "
                "FROM activos WHERE id=%s FOR UPDATE", (identificador,),
            )
            anterior = cursor.fetchone()
            if anterior is None:
                raise db.ErrorGestion("El activo ya no está disponible.")
            codigo = anterior[0]
            if datos == anterior[1:]:
                return
            cursor.execute(
                "UPDATE activos SET nombre=%s,tipo=%s,dependencia=%s,responsable=%s,"
                "criticidad=%s,referencia=%s,activo=%s,responsable_id=%s,ipv4=%s WHERE id=%s", (*datos, identificador),
            )
        campos = ("codigo", "nombre", "tipo", "dependencia", "responsable", "criticidad", "referencia", "activo",
                  "responsable_id", "ipv4")
        detalle = {"antes": dict(zip(campos, anterior)) if anterior else None,
                   "despues": dict(zip(campos, (codigo, *datos)))}
        db.auditar(cursor, actor, "editar_activo" if anterior else "crear_activo", identificador,
                   json.dumps(detalle, ensure_ascii=False, indent=2))
        return identificador


def codigo_roe(identificador):
    return f"ROE-{identificador:06d}"


def registrar_roe(actor, sede, referencia, activos):
    with db.gestion(actor, "registrar_roe") as cursor:
        activos = tuple(sorted(set(activos)))
        if not activos:
            raise db.ErrorGestion("Selecciona al menos un activo vigente.")
        marcas = ",".join("%s" for _ in activos)
        cursor.execute(f"SELECT COUNT(*) FROM activos WHERE activo=TRUE AND id IN ({marcas})", activos)
        if cursor.fetchone()[0] != len(activos):
            raise db.ErrorGestion("Alguno de los activos seleccionados ya no está vigente.")
        sede = texto(sede, 120, "la sede")
        referencia = texto(referencia, 120, "la referencia del documento firmado")
        cursor.execute("INSERT INTO documentos_roe (sede,referencia,creado_por) VALUES (%s,%s,%s)",
                       (sede, referencia, actor))
        identificador = cursor.lastrowid
        cursor.executemany("INSERT INTO documentos_roe_activos (roe_id,activo_id) VALUES (%s,%s)",
                           [(identificador, activo) for activo in activos])
        db.auditar(cursor, actor, "registrar_roe", identificador,
                   json.dumps({"sede": sede, "referencia": referencia, "activos": activos}, ensure_ascii=False))
        return identificador


def listar_roes(actor, activo=None):
    with consulta(actor) as cursor:
        cursor.execute(
            "SELECT r.id,r.sede,r.referencia,COUNT(v.activo_id) FROM documentos_roe r "
            "JOIN documentos_roe_activos v ON v.roe_id=r.id "
            "WHERE (%s IS NULL OR EXISTS (SELECT 1 FROM documentos_roe_activos x "
            "WHERE x.roe_id=r.id AND x.activo_id=%s)) "
            "GROUP BY r.id,r.sede,r.referencia ORDER BY r.id DESC", (activo, activo),
        )
        return cursor.fetchall()


def activos_del_roe(actor, roe):
    with consulta(actor) as cursor:
        cursor.execute(
            "SELECT a.codigo,a.nombre FROM activos a JOIN documentos_roe_activos v ON v.activo_id=a.id "
            "WHERE v.roe_id=%s ORDER BY a.codigo", (roe,),
        )
        return cursor.fetchall()


def autorizar(actor, activo, ip, red, roe, aprobador, desde, hasta, limites, tecnicas, roe_id=None):
    with db.gestion(actor, "autorizar_alcance", activo) as cursor:
        try:
            direccion, subred = IPv4Address(ip.strip()), IPv4Network(red.strip())
            inicio, fin = date.fromisoformat(desde.strip()), date.fromisoformat(hasta.strip())
        except ValueError as error:
            raise db.ErrorGestion("Usa IPv4, una subred CIDR y fechas en formato AAAA-MM-DD.") from error
        if direccion not in subred or fin < inicio:
            raise db.ErrorGestion("La IP debe pertenecer a la subred y la vigencia debe ser válida.")
        if not tecnicas or any(tecnica not in TECNICAS for tecnica in tecnicas):
            raise db.ErrorGestion("Selecciona las técnicas autorizadas por el RoE.")
        cursor.execute("SELECT 1 FROM activos WHERE id=%s AND activo=TRUE", (activo,))
        if cursor.fetchone() is None:
            raise db.ErrorGestion("Selecciona un activo vigente del inventario.")
        cursor.execute(
            "SELECT 1 FROM alcances_activo WHERE ip=%s AND red=%s AND revocado=FALSE "
            "AND desde<=%s AND hasta>=%s", (str(direccion), str(subred), fin, inicio),
        )
        if cursor.fetchone():
            raise db.ErrorGestion("Ya existe una autorización superpuesta para esa IP y subred.")
        if roe_id is not None:
            cursor.execute(
                "SELECT 1 FROM documentos_roe_activos WHERE roe_id=%s AND activo_id=%s", (roe_id, activo),
            )
            if cursor.fetchone() is None:
                raise db.ErrorGestion("El RoE seleccionado no incluye este activo.")
            roe = codigo_roe(roe_id)
        referencia = texto(roe, 120, "la referencia del RoE")
        cursor.execute(
            "INSERT INTO alcances_activo (activo_id,ip,red,roe,aprobador,desde,hasta,tecnicas,limites,registrado_por,roe_id) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (activo, str(direccion), str(subred), referencia, texto(aprobador, 120, "el aprobador"),
             inicio, fin, "|".join(tecnicas), texto(limites, 255, "los límites", False), actor, roe_id),
        )
        db.auditar(cursor, actor, "autorizar_alcance", cursor.lastrowid, referencia)


def revocar(actor, alcance):
    with db.gestion(actor, "revocar_alcance", alcance) as cursor:
        cursor.execute("UPDATE alcances_activo SET revocado=TRUE WHERE id=%s AND revocado=FALSE", (alcance,))
        if cursor.rowcount != 1:
            raise db.ErrorGestion("La autorización ya está revocada o no existe.")
        db.auditar(cursor, actor, "revocar_alcance", alcance, "Autorización revocada")


def detalle_activo(actor, activo):
    with consulta(actor) as cursor:
        cursor.execute(
            "SELECT id,ip,red,roe,aprobador,desde,hasta,tecnicas,revocado,limites "
            "FROM alcances_activo WHERE activo_id=%s ORDER BY desde DESC,id DESC", (activo,),
        )
        alcances = cursor.fetchall()
        cursor.execute(
            "SELECT e.id,d.ip,e.iniciado_en,e.resultado,a.roe FROM escaneos_activo v "
            "JOIN alcances_activo a ON a.id=v.alcance_id JOIN escaneos e ON e.id=v.escaneo_id "
            "JOIN direcciones d ON d.id=e.direccion_id WHERE a.activo_id=%s ORDER BY e.id DESC", (activo,),
        )
        return alcances, cursor.fetchall()


def buscar_alcances_ip(actor, prefijo):
    prefijo = prefijo.strip()
    if not prefijo or len(prefijo) > 15 or any(c not in "0123456789." for c in prefijo):
        raise db.ErrorGestion("Escribe una IPv4 o un prefijo, por ejemplo 192.168.1.")
    try:
        patron = str(IPv4Address(prefijo))
    except ValueError:
        if not prefijo.endswith(".") or not all(
            parte.isdigit() and 0 <= int(parte) <= 255 for parte in prefijo[:-1].split(".")
        ):
            raise db.ErrorGestion("Escribe una IPv4 completa o un prefijo terminado en punto.") from None
        patron = prefijo + "%"
    with consulta(actor) as cursor:
        cursor.execute("""
            SELECT r.id,r.ip,r.red,r.roe,r.aprobador,r.desde,r.hasta,r.tecnicas,r.revocado,r.limites,
                   a.codigo,a.activo
            FROM alcances_activo r JOIN activos a ON a.id=r.activo_id
            WHERE r.ip LIKE %s ORDER BY INET_ATON(r.ip),r.id DESC
        """, (patron,))
        return cursor.fetchall()


def alcance_para(actor, ip, red, tecnica=None):
    with consulta(actor) as cursor:
        dia = hoy()
        cursor.execute(
            "SELECT a.id, a.roe, a.tecnicas, i.codigo FROM alcances_activo a "
            "JOIN activos i ON i.id=a.activo_id WHERE a.ip=%s AND a.red=%s AND a.revocado=FALSE "
            "AND i.activo=TRUE AND a.desde<=%s AND a.hasta>=%s",
            (str(ip), str(red), dia, dia),
        )
        alcance = cursor.fetchone()
        if tecnica and (alcance is None or tecnica not in alcance[2].split("|")):
            raise db.ErrorGestion("Registra primero un RoE vigente para esta IP y subred con permiso Nmap y PTR.")
        return alcance
