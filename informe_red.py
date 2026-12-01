from html import escape
import json


def version_servicio(detalle):
    datos = json.loads(detalle)
    version = " ".join(datos[campo] for campo in ("product", "version", "extrainfo") if datos.get(campo))
    return version or "Sin versión identificada"


def observaciones_tcp(detalle):
    estados = {"open": "abierto", "closed": "cerrado", "filtered": "filtrado",
               "open|filtered": "abierto o filtrado"}
    return " · ".join(
        f"{metodo}: {estados.get(estado, estado)}"
        for metodo, estado in json.loads(detalle).get("observaciones_tcp", {}).items()
    )


def detalle_etapa(etapa, estado, detalle):
    if etapa == "Pasivo":
        datos = json.loads(detalle)
        nombres = ", ".join(datos["nombres_cache"]) or "sin nombres disponibles"
        return " ".join((f"ARP: {datos['mac_arp'] or 'sin MAC disponible'}. Caché DNS: {nombres}.",
                         *datos["avisos"]))
    if etapa == "DNS":
        datos = json.loads(detalle)
        registros = ", ".join(
            f"{ptr['nombre']} (TTL {ptr['ttl']} s)" if ptr["ttl"] is not None else ptr["nombre"]
            for ptr in datos["ptr"]
        )
        return f"{datos['consulta']} · {registros or datos.get('error', 'Sin registro PTR.')}"
    if etapa != "SO" or estado not in ("Estimado", "No identificado"):
        return detalle
    candidatos = json.loads(detalle)
    return "; ".join(
        f"{sistema['nombre']} ({sistema['coincidencia']} % de coincidencia)"
        for sistema in candidatos
    ) or "Nmap no obtuvo una huella concluyente."


def tabla(columnas, filas):
    cabecera = "".join(f"<th scope='col'>{escape(columna)}</th>" for columna in columnas)
    contenido = "".join(
        "<tr>" + "".join(f"<td>{escape(str(celda))}</td>" for celda in fila) + "</tr>"
        for fila in filas
    )
    return f"<table><thead><tr>{cabecera}</tr></thead><tbody>{contenido}</tbody></table>"


def generar_html(escaneo, datos):
    equipo, etapas, puertos = datos
    ip, red, ip_local, interfaz, mac, inicio, estado, usuario, activo, roe = equipo
    identidad = tabla(
        ("Dato", "Valor"),
        (("IPv4", ip), ("MAC", mac or "Sin dato"), ("Red", red), ("IPv4 local", ip_local),
         ("Interfaz", interfaz), ("Inicio UTC", inicio), ("Usuario", usuario), ("Resultado", estado),
         ("Activo", activo or "Sin vínculo"), ("RoE", roe or "Sin vínculo")),
    )
    resultados = tabla(
        ("Etapa", "Resultado", "Detalle"),
        ((etapa, resultado, detalle_etapa(etapa, resultado, detalle))
         for etapa, resultado, detalle in etapas),
    )
    pasivo = len(etapas) == 1 and etapas[0][0] == "Pasivo"
    inventario = tabla(
        ("Puerto", "Protocolo", "Estado", "Servicio", "Producto y versión", "Comparación TCP"),
        ((puerto, protocolo.upper(), estado_puerto, servicio or "Sin identificar", version_servicio(detalle),
          observaciones_tcp(detalle))
         for puerto, protocolo, servicio, detalle, estado_puerto in puertos),
    ) if puertos else "<p>El escaneo no registró puertos en la tabla de resultados.</p>"
    if pasivo:
        inventario = "<p>Este reconocimiento solo consultó las cachés locales.</p>"
    abiertos = sum(puerto[4] == "open" for puerto in puertos)
    resumen = "Reconocimiento pasivo" if pasivo else f"{abiertos} puertos abiertos"
    pendientes = []
    if abiertos:
        pendientes.append("Confirma con el responsable del activo que los servicios abiertos sean necesarios y que sus versiones se mantengan actualizadas.")
    if any(fila[4] == "open|filtered" for fila in puertos) or any(
        "open|filtered" in etapa[2] for etapa in etapas
    ):
        pendientes.append("Verifica los puertos «open|filtered» con la configuración local del servicio y del firewall.")
    if not abiertos and any(etapa in ("TCP", "TCP SYN", "UDP") for etapa, _, _ in etapas):
        pendientes.append("Revisa el alcance y el resultado de cada etapa antes de concluir que el equipo carece de servicios expuestos.")
    if any(etapa == "SO" for etapa, _, _ in etapas):
        pendientes.append("Contrasta la estimación del sistema operativo con el inventario del activo.")
    if any(fase[0] in ("TCP SYN", "UDP", "SO") and fase[1] == "Error" for fase in etapas):
        pendientes.append("Revisa las etapas con error y los permisos de captura de Npcap antes de repetir la medición.")
    if any(fase[0] == "Pasivo" for fase in etapas):
        pendientes.append("Contrasta los nombres y la MAC con el inventario. Las cachés y los registros DNS pueden estar desactualizados.")
    seguimiento = "".join(f"<li>{escape(punto)}</li>" for punto in pendientes)
    return f"""<!doctype html>
<html lang="es">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Informe de red {escape(str(escaneo))}</title>
<style>
body {{ font: 16px/1.5 Segoe UI, sans-serif; color: #172c42; margin: 2rem auto;
       padding: 0 1rem; max-width: 68rem; }}
table {{ width: 100%; border-collapse: collapse; }}
th, td {{ text-align: left; padding: .5rem; border-bottom: 1px solid #cad5df; }}
th {{ background: #eaf2f7; }}
@media print {{ body {{ margin: 0; color: black; }} tr {{ break-inside: avoid; }} }}
</style>
<main>
<h1>Informe de diagnóstico de red</h1>
<p>Escaneo {escape(str(escaneo))} · {escape(ip)} · {resumen}</p>
{identidad}
<h2>Resultados por etapa</h2>
{resultados}
<h2>Puertos y servicios</h2>
{inventario}
<h2>Verificaciones del caso</h2>
<ul>{seguimiento}</ul>
</main>
</html>"""
