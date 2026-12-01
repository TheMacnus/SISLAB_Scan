from datetime import datetime, timedelta, timezone
from ipaddress import IPv4Address
import json
import re
from xml.etree import ElementTree

from diagnostico import ErrorDiagnostico, Etapa, guardar_escaneo, interpretar_xml, transaccion
from inventario import TECNICAS, hoy


LIMITE_XML = 2 * 1024 * 1024


def alcances(actor):
    dia = hoy()
    with transaccion(actor) as cursor:
        cursor.execute("""
            SELECT r.id,a.codigo,a.nombre,r.ip,r.red,r.roe,r.desde,r.hasta
            FROM alcances_activo r JOIN activos a ON a.id=r.activo_id
            WHERE a.activo=TRUE AND r.revocado=FALSE AND r.desde<=%s AND r.hasta>=%s
            AND FIND_IN_SET(%s, REPLACE(r.tecnicas,'|',','))
            ORDER BY a.codigo,r.ip
        """, (dia, dia, TECNICAS[0]))
        return cursor.fetchall()


def importar(actor, alcance_id, archivo):
    alcance = next((fila for fila in alcances(actor) if fila[0] == alcance_id), None)
    if not alcance:
        raise ErrorDiagnostico("Selecciona un alcance vigente que autorice Nmap.")
    xml = archivo.read(LIMITE_XML + 1)
    if not xml or len(xml) > LIMITE_XML:
        raise ErrorDiagnostico("Selecciona un informe XML de hasta 2 MiB.")
    try:
        texto = xml.decode("utf-8-sig")
        limpio = texto.replace("<!DOCTYPE nmaprun>", "")
        if "<!DOCTYPE" in limpio or "<!ENTITY" in limpio:
            raise ValueError
        raiz = ElementTree.fromstring(limpio)
        if raiz.tag != "nmaprun" or raiz.get("scanner") != "nmap":
            raise ValueError
        inicio = datetime.fromtimestamp(int(raiz.attrib["start"]), timezone.utc)
        objetivo = IPv4Address(alcance[3])
        hosts = raiz.findall("host")
        ips = [host.find("address[@addrtype='ipv4']") for host in hosts]
        if len(ips) != 1 or ips[0] is None or ips[0].get("addr") != str(objetivo):
            raise ErrorDiagnostico("El XML debe corresponder únicamente a la IPv4 del alcance seleccionado.")
        fecha = inicio.astimezone(timezone(timedelta(hours=-5))).date()
        if not alcance[6] <= fecha <= alcance[7] or inicio > datetime.now(timezone.utc) + timedelta(minutes=5):
            raise ErrorDiagnostico("La fecha del XML debe estar dentro de la vigencia del RoE.")
        resultado = interpretar_xml(limpio, objetivo)
        if resultado.mac and not re.fullmatch(r"(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}", resultado.mac):
            raise ValueError
        for puerto, protocolo, servicio, _, _ in resultado.puertos:
            if not 0 <= puerto <= 65535 or protocolo not in ("tcp", "udp") or len(servicio) > 255:
                raise ValueError
    except (ValueError, KeyError, ElementTree.ParseError, OSError) as error:
        raise ErrorDiagnostico("El archivo debe ser un XML válido exportado por Nmap.") from error
    etapas = [Etapa("Importado", resultado.estado, "XML aportado por un usuario desde el portal.", xml)]
    if resultado.sistemas:
        etapas.append(Etapa("SO", "Estimado", json.dumps(resultado.sistemas, ensure_ascii=False)))
    puertos = list({(fila[0], fila[1]): fila for fila in resultado.puertos}.values())
    return guardar_escaneo(actor, objetivo, None, inicio.replace(tzinfo=None),
                           f"Importado · {resultado.estado}", b"", resultado.mac, etapas, puertos,
                           alcance_id, red_importada=alcance[4])
