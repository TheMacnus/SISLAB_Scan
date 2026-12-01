import json

import base_datos as db
from diagnostico import transaccion
from inventario import hoy, TECNICAS, texto


ESTADOS = ("Pendiente", "Aprobada", "Rechazada", "Con informe")


def crear(actor, activo, motivo):
    with transaccion(actor) as cursor:
        motivo = texto(motivo, 600, "el motivo")
        cursor.execute("SELECT 1 FROM activos WHERE id=%s AND activo=TRUE", (activo,))
        if cursor.fetchone() is None:
            raise db.ErrorGestion("Selecciona un activo vigente del inventario.")
        cursor.execute(
            "INSERT INTO solicitudes_diagnostico (activo_id,solicitante_id,motivo,creado_utc) "
            "VALUES (%s,%s,%s,UTC_TIMESTAMP())", (activo, actor, motivo),
        )
        solicitud = cursor.lastrowid
        db.auditar(cursor, actor, "solicitar_diagnostico", solicitud, f"Activo {activo} · {motivo}")


def alcance_valido(cursor, activo, alcance):
    dia = hoy()
    cursor.execute(
        "SELECT r.tecnicas FROM alcances_activo r JOIN activos a ON a.id=r.activo_id "
        "WHERE r.id=%s AND r.activo_id=%s AND a.activo=TRUE AND r.revocado=FALSE "
        "AND r.desde<=%s AND r.hasta>=%s", (alcance, activo, dia, dia),
    )
    fila = cursor.fetchone()
    if fila is None or TECNICAS[0] not in fila[0].split("|"):
        raise db.ErrorGestion("Selecciona un RoE vigente que autorice Nmap y PTR para este activo.")


def revisar(actor, solicitud, accion, decision, alcance=None, escaneo=None):
    with transaccion(actor) as cursor:
        cursor.execute("SELECT rol_id FROM usuarios WHERE id=%s AND activo=TRUE", (actor,))
        if cursor.fetchone() != (db.ADMINISTRADOR,):
            raise db.ErrorGestion("Solo un administrador puede revisar solicitudes.")
        cursor.execute(
            "SELECT activo_id,estado,alcance_id,revisado_utc FROM solicitudes_diagnostico "
            "WHERE id=%s FOR UPDATE", (solicitud,),
        )
        fila = cursor.fetchone()
        if fila is None:
            raise db.ErrorGestion("La solicitud ya no está disponible.")
        activo, anterior, alcance_aprobado, revisado = fila
        if accion in ("aprobar", "rechazar") and anterior == "Pendiente":
            nota = texto(decision, 600, "la observación", accion == "rechazar")
            nuevo = "Aprobada" if accion == "aprobar" else "Rechazada"
            if accion == "aprobar":
                alcance_valido(cursor, activo, alcance)
            else:
                alcance = None
            cursor.execute(
                "UPDATE solicitudes_diagnostico SET estado=%s,alcance_id=%s,revisor_id=%s,decision=%s,"
                "revisado_utc=UTC_TIMESTAMP() WHERE id=%s", (nuevo, alcance, actor, nota, solicitud),
            )
        elif accion == "vincular" and anterior == "Aprobada":
            cursor.execute(
                "SELECT 1 FROM escaneos_activo v JOIN escaneos e ON e.id=v.escaneo_id "
                "WHERE v.escaneo_id=%s AND v.alcance_id=%s AND e.iniciado_en >= %s "
                "AND EXISTS (SELECT 1 FROM etapas_escaneo t WHERE t.escaneo_id=e.id "
                "AND t.etapa IN ('TCP','TCP SYN','UDP') AND t.xml_nmap IS NOT NULL) "
                "AND NOT EXISTS (SELECT 1 FROM solicitudes_diagnostico s WHERE s.escaneo_id=e.id)",
                (escaneo, alcance_aprobado, revisado),
            )
            if cursor.fetchone() is None:
                raise db.ErrorGestion("Selecciona un informe activo posterior a la aprobación, del mismo RoE y sin vínculo previo.")
            cursor.execute(
                "UPDATE solicitudes_diagnostico SET estado='Con informe', escaneo_id=%s WHERE id=%s",
                (escaneo, solicitud),
            )
            nuevo, nota, alcance = "Con informe", "", alcance_aprobado
        else:
            raise db.ErrorGestion("Esa acción no está disponible para el estado actual.")
        db.auditar(cursor, actor, "revisar_solicitud", solicitud, json.dumps(
            {"antes": anterior, "despues": nuevo, "alcance": alcance,
             "informe": escaneo if nuevo == "Con informe" else None, "nota": nota},
            ensure_ascii=False,
        ))


def listar(actor, administrador, estado=None):
    with transaccion(actor) as cursor:
        cursor.execute("""
            SELECT s.id,s.activo_id,a.codigo,a.nombre,u.usuario,s.motivo,s.estado,s.creado_utc,
                   r.roe,r.ip,rev.usuario,s.decision,s.escaneo_id,s.alcance_id
            FROM solicitudes_diagnostico s JOIN activos a ON a.id=s.activo_id
            JOIN usuarios u ON u.id=s.solicitante_id
            LEFT JOIN usuarios rev ON rev.id=s.revisor_id
            LEFT JOIN alcances_activo r ON r.id=s.alcance_id
            WHERE (%s OR s.solicitante_id=%s) AND (%s IS NULL OR s.estado=%s)
            ORDER BY s.id DESC
        """, (administrador, actor, estado, estado))
        filas = cursor.fetchall()
        if not administrador:
            return filas, {}, {}
        dia = hoy()
        cursor.execute("""
            SELECT r.activo_id,r.id,r.roe,r.ip FROM alcances_activo r JOIN activos a ON a.id=r.activo_id
            WHERE a.activo=TRUE AND r.revocado=FALSE AND r.desde<=%s AND r.hasta>=%s
              AND FIND_IN_SET(%s, REPLACE(r.tecnicas,'|',','))
            ORDER BY r.ip,r.id
        """, (dia, dia, TECNICAS[0]))
        alcances = {}
        for activo, identificador, roe, ip in cursor.fetchall():
            alcances.setdefault(activo, []).append((identificador, roe, ip))
        cursor.execute("""
            SELECT s.id,e.id,e.iniciado_en,e.resultado
            FROM solicitudes_diagnostico s JOIN escaneos_activo v ON v.alcance_id=s.alcance_id
            JOIN escaneos e ON e.id=v.escaneo_id
            WHERE s.estado='Aprobada' AND e.iniciado_en>=s.revisado_utc
              AND EXISTS (SELECT 1 FROM etapas_escaneo t WHERE t.escaneo_id=e.id
                  AND t.etapa IN ('TCP','TCP SYN','UDP') AND t.xml_nmap IS NOT NULL)
              AND NOT EXISTS (SELECT 1 FROM solicitudes_diagnostico otra WHERE otra.escaneo_id=e.id)
            ORDER BY e.id DESC
        """)
        informes = {}
        for solicitud, *informe in cursor.fetchall():
            informes.setdefault(solicitud, []).append(informe)
        return filas, alcances, informes
