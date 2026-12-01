from decimal import Decimal, InvalidOperation
import json
import re

import base_datos as db
from diagnostico import transaccion
from inventario import texto


ESTADOS = ("Pendiente", "Confirmado", "Descartado")
SEVERIDADES = ("Nula", "Baja", "Media", "Alta", "Crítica")
CAMPOS = ("activo_id", "titulo", "cve", "cvss", "evidencia", "estado", "severidad_manual", "motivo")


def clasificar(cvss):
    if cvss is None:
        return "Sin evaluar"
    for minimo, severidad in zip((9, 7, 4, Decimal("0.1"), 0), reversed(SEVERIDADES)):
        if cvss >= minimo:
            return severidad


def puntaje_cvss(valor):
    if not valor.strip():
        return None
    try:
        puntaje = Decimal(valor.strip().replace(",", "."))
        if puntaje.is_finite() and 0 <= puntaje <= 10 and puntaje == puntaje.quantize(Decimal("0.1")):
            return puntaje.quantize(Decimal("0.1"))
    except InvalidOperation:
        pass
    raise db.ErrorGestion("Usa un puntaje CVSS de 0 a 10 con un decimal como máximo.")


def listar(actor):
    with transaccion(actor) as cursor:
        cursor.execute("""
            SELECT h.id,h.activo_id,h.titulo,h.cve,h.cvss,h.evidencia,h.estado,
                   h.severidad_manual,h.motivo,a.codigo
            FROM hallazgos h JOIN activos a ON a.id=h.activo_id
            ORDER BY h.id DESC
        """)
        return cursor.fetchall()


def guardar(actor, identificador, activo, titulo, cve, cvss, evidencia, estado, manual, motivo):
    try:
        return guardar_con_auditoria(actor, identificador, activo, titulo, cve, cvss,
                                     evidencia, estado, manual, motivo)
    except (db.ErrorGestion, db.pymysql.MySQLError) as error:
        db.registrar_incidente("guardar_hallazgo", actor, identificador, error)
        raise


def guardar_con_auditoria(actor, identificador, activo, titulo, cve, cvss, evidencia, estado, manual, motivo):
    with transaccion(actor) as cursor:
        titulo = texto(titulo, 120, "el título")
        cve = texto(cve, 32, "el CVE", False).upper()
        if cve and not re.fullmatch(r"CVE-[0-9]{4}-[0-9]{4,}", cve):
            raise db.ErrorGestion("Escribe un CVE válido o deja ese campo vacío.")
        puntaje = puntaje_cvss(cvss)
        evidencia = texto(evidencia, 1000, "la evidencia", estado == "Confirmado")
        motivo = texto(motivo, 500, "el motivo del ajuste manual", bool(manual))
        if estado not in ESTADOS or (manual and manual not in SEVERIDADES):
            raise db.ErrorGestion("Selecciona un estado y una severidad válidos.")
        valores = (activo, titulo, cve, puntaje, evidencia, estado, manual or None, motivo)
        anterior = None
        if identificador is None:
            cursor.execute(
                "INSERT INTO hallazgos (activo_id,titulo,cve,cvss,evidencia,estado,severidad_manual,motivo) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s)", valores,
            )
            identificador = cursor.lastrowid
        else:
            cursor.execute(
                "SELECT activo_id,titulo,cve,cvss,evidencia,estado,severidad_manual,motivo "
                "FROM hallazgos WHERE id=%s FOR UPDATE", (identificador,),
            )
            anterior = cursor.fetchone()
            if anterior is None:
                raise db.ErrorGestion("Ese hallazgo ya no está disponible.")
            if valores == anterior:
                return identificador
            if anterior[6] and not manual and not motivo:
                raise db.ErrorGestion("Indica por qué se restablece la clasificación automática.")
            cursor.execute(
                "UPDATE hallazgos SET activo_id=%s,titulo=%s,cve=%s,cvss=%s,evidencia=%s,"
                "estado=%s,severidad_manual=%s,motivo=%s WHERE id=%s", (*valores, identificador),
            )
        detalle = {
            "antes": dict(zip(CAMPOS, anterior)) if anterior else None,
            "despues": dict(zip(CAMPOS, valores)),
            "severidad_automatica": clasificar(puntaje),
            "severidad_aplicada": manual or clasificar(puntaje),
        }
        db.auditar(cursor, actor, "editar_hallazgo" if anterior else "crear_hallazgo", identificador,
                   json.dumps(detalle, ensure_ascii=False, default=str, indent=2))
    return identificador


def listar_auditoria(actor):
    with transaccion(actor) as cursor:
        cursor.execute("SELECT rol_id FROM usuarios WHERE id=%s AND activo=TRUE", (actor,))
        if cursor.fetchone() != (db.ADMINISTRADOR,):
            raise db.ErrorGestion("La auditoría se consulta con una cuenta de administrador.")
        cursor.execute("""
            SELECT a.id, a.creado_en, COALESCE(u.usuario, CONCAT('ID ', a.actor_id)),
                   a.accion, a.objetivo_id, a.detalle
            FROM auditoria a LEFT JOIN usuarios u ON u.id=a.actor_id ORDER BY a.id DESC
        """)
        return cursor.fetchall()
