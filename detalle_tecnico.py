from collections import Counter
from xml.etree import ElementTree

from diagnostico import ErrorDiagnostico, transaccion


def resumir_xml(xml, ip):
    try:
        raiz = ElementTree.fromstring(xml)
    except ElementTree.ParseError:
        return {"aviso": "El XML guardado no se pudo interpretar."}
    final = raiz.find("runstats/finished")
    resumen = {
        "version": raiz.get("version"),
        "duracion": final.get("elapsed") if final is not None else None,
        "estado_host": None, "motivo_host": None, "latencia": None, "mac": None,
        "fabricante": None, "grupos": [], "totales": [], "observaciones": [], "sistemas": [],
    }
    for host in raiz.findall("host"):
        if not any(a.get("addr") == ip for a in host.findall("address[@addrtype='ipv4']")):
            continue
        estado = host.find("status")
        if estado is not None:
            resumen["estado_host"], resumen["motivo_host"] = estado.get("state"), estado.get("reason")
        tiempos = host.find("times")
        if tiempos is not None and tiempos.get("srtt", "").isdigit():
            resumen["latencia"] = round(int(tiempos.get("srtt")) / 1000, 2)
        mac = host.find("address[@addrtype='mac']")
        if mac is not None:
            resumen["mac"], resumen["fabricante"] = mac.get("addr"), mac.get("vendor")
        totales = Counter()
        for grupo in host.findall("ports/extraports"):
            estado_grupo, cantidad = grupo.get("state", "Sin clasificar"), grupo.get("count", "0")
            if cantidad.isdigit():
                totales[estado_grupo] += int(cantidad)
            motivos = [f"{razon.get('reason', '')}: {razon.get('count', '')}"
                       for razon in grupo.findall("extrareasons")]
            resumen["grupos"].append((estado_grupo, cantidad, ", ".join(motivos)))
        for puerto in host.findall("ports/port"):
            estado = puerto.find("state")
            if estado is None:
                continue
            valor = estado.get("state", "Sin clasificar")
            totales[valor] += 1
            servicio = puerto.find("service")
            datos = servicio.attrib if servicio is not None else {}
            producto = " ".join(datos[c] for c in ("product", "version", "extrainfo") if datos.get(c))
            resumen["observaciones"].append((
                puerto.get("protocol", "").upper(), puerto.get("portid", ""), valor,
                estado.get("reason", ""), datos.get("name", ""), producto,
                datos.get("method", ""), datos.get("conf", ""),
            ))
        resumen["totales"] = sorted(totales.items())
        resumen["sistemas"] = [
            (coincidencia.get("name", ""), coincidencia.get("accuracy", ""),
             ", ".join(sorted({
                 " ".join(c.get(campo) for campo in ("vendor", "osfamily", "osgen", "type") if c.get(campo))
                 for c in coincidencia.findall("osclass")
             } - {""})))
            for coincidencia in host.findall("os/osmatch")
        ]
        break
    if resumen["estado_host"] is None:
        resumen["aviso"] = "El XML no contiene una respuesta individual de la IPv4 del diagnóstico."
    return resumen


def consultar(actor, identificador):
    with transaccion(actor) as cursor:
        cursor.execute("""
            SELECT d.ip,e.red,e.ip_local,e.interfaz,e.mac,e.iniciado_en,e.resultado,u.usuario,a.codigo,r.roe,
                   e.xml_nmap
            FROM escaneos e JOIN direcciones d ON d.id=e.direccion_id
            JOIN usuarios u ON u.id=e.usuario_id
            LEFT JOIN escaneos_activo v ON v.escaneo_id=e.id
            LEFT JOIN alcances_activo r ON r.id=v.alcance_id
            LEFT JOIN activos a ON a.id=r.activo_id
            WHERE e.id=%s
        """, (identificador,))
        cabecera = cursor.fetchone()
        if cabecera is None:
            raise ErrorDiagnostico("No se encontró el escaneo.")
        cursor.execute("""
            SELECT etapa,resultado,xml_nmap FROM etapas_escaneo WHERE escaneo_id=%s
            ORDER BY FIELD(etapa,'Prueba','Pasivo','DNS','TCP','TCP SYN','UDP','SO','Importado')
        """, (identificador,))
        etapas = cursor.fetchall()
    if not etapas and cabecera[-1]:
        etapas = (("TCP", cabecera[6], cabecera[-1]),)
    return {
        "id": identificador,
        "equipo": cabecera[:-1],
        "etapas": [(nombre, estado, resumir_xml(xml, cabecera[0]) if xml else
                    {"aviso": "Esta etapa no tiene evidencia XML."})
                   for nombre, estado, xml in etapas],
    }


def datos_etapa(resumen):
    campos = (
        ("Nmap", "version"), ("Duración (s)", "duracion"), ("Estado del equipo", "estado_host"),
        ("Motivo", "motivo_host"), ("Latencia (ms)", "latencia"), ("MAC", "mac"), ("Fabricante", "fabricante"),
    )
    return [(etiqueta, resumen[clave]) for etiqueta, clave in campos
            if resumen.get(clave) is not None and resumen[clave] != ""]
