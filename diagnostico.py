from contextlib import contextmanager
from datetime import datetime, timezone
from ipaddress import IPv4Address, IPv4Interface, IPv4Network
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic
from typing import NamedTuple
from xml.etree import ElementTree
from io import BytesIO
from zipfile import ZipFile, ZIP_DEFLATED

import base_datos as db
import inventario as activos


class ErrorDiagnostico(RuntimeError):
    pass


class AlcanceRequerido(ErrorDiagnostico):
    pass


REDES_PRUEBA = tuple(IPv4Network(red) for red in (
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16",
))
METODOS_TCP = {"TCP": ("Conexión TCP", "-sT"), "TCP SYN": ("SYN con Npcap", "-sS")}

class Interfaz(NamedTuple):
    nombre: str
    direccion: IPv4Interface


class Vecino(NamedTuple):
    interfaz: Interfaz
    ip: IPv4Address
    mac: str


class Etapa(NamedTuple):
    nombre: str
    estado: str
    detalle: str
    xml: bytes | None = None


class ResultadoNmap(NamedTuple):
    estado: str
    mac: str | None
    puertos: list
    sistemas: list
    agrupados: list


SCRIPT_INTERFACES = """
$ErrorActionPreference = 'Stop'
$lista = @(
    foreach ($adaptador in [Net.NetworkInformation.NetworkInterface]::GetAllNetworkInterfaces()) {
        if ($adaptador.OperationalStatus -ne 'Up' -or
            $adaptador.NetworkInterfaceType -eq 'Loopback') { continue }
        foreach ($item in $adaptador.GetIPProperties().UnicastAddresses) {
            if ($item.Address.AddressFamily -eq 'InterNetwork') {
                @{ nombre = $adaptador.Name; direccion = "$($item.Address)/$($item.PrefixLength)" }
            }
        }
    }
)
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
ConvertTo-Json -InputObject $lista -Compress
"""


def ejecutar(argumentos, tiempo):
    try:
        return subprocess.run(argumentos, capture_output=True, timeout=tiempo,
                              creationflags=subprocess.CREATE_NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise ErrorDiagnostico("No se pudo ejecutar la herramienta o se agotó el tiempo de espera.") from error


def interfaces_windows():
    salida = ejecutar(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
                       SCRIPT_INTERFACES], 15)
    if salida.returncode:
        raise ErrorDiagnostico("Windows no pudo consultar las interfaces de red.")
    return tuple(Interfaz(item["nombre"], IPv4Interface(item["direccion"]))
                 for item in json.loads(salida.stdout))


def leer_vecinos(interfaces):
    salida = ejecutar(["arp.exe", "-a"], 10)
    listado = salida.stdout.decode("oem", errors="replace")
    if (salida.returncode or salida.stderr.strip() or "no se puede recuperar" in listado.lower()
            or "could not" in listado.lower() or "access is denied" in listado.lower()):
        raise ErrorDiagnostico("Windows no pudo consultar la caché ARP.")
    por_ip = {str(interfaz.direccion.ip): interfaz for interfaz in interfaces}
    interfaz = None
    vecinos = []
    for linea in listado.splitlines():
        cabecera = re.search(r"(\d+\.\d+\.\d+\.\d+)\s+---\s+0x", linea)
        if cabecera:
            interfaz = por_ip.get(cabecera[1])
        if interfaz is None:
            continue
        entrada = re.match(r"\s*(\d+\.\d+\.\d+\.\d+)\s+([0-9a-f-]{17})\s", linea, re.I)
        if entrada:
            ip, mac = IPv4Address(entrada[1]), entrada[2].replace("-", ":").upper()
            if ip_util(ip, interfaz) and not (int(mac[:2], 16) & 1) and mac != "00:00:00:00:00:00":
                vecinos.append(Vecino(interfaz, ip, mac))
    return vecinos


def consulta_windows(script):
    salida = ejecutar(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script], 12)
    if salida.returncode:
        raise ErrorDiagnostico("Windows no pudo completar la consulta.")
    try:
        return json.loads(salida.stdout)
    except ValueError as error:
        raise ErrorDiagnostico("Windows devolvió un resultado ilegible.") from error


def dns_cache(destino):
    return consulta_windows(f"""
        $ErrorActionPreference = 'Stop'
        [Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
        $nombres = @(Get-DnsClientCache -Type A -Data '{destino}' |
            ForEach-Object {{ $_.RecordName }} | Where-Object {{ $_ }} | Sort-Object -Unique)
        ConvertTo-Json -InputObject $nombres -Compress
    """)


def dns_inverso(destino):
    return consulta_windows(f"""
        $ErrorActionPreference = 'Stop'
        [Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
        try {{
            $registros = @(Resolve-DnsName -Name '{destino.reverse_pointer}' -Type PTR -DnsOnly -NoHostsFile -QuickTimeout |
                Where-Object {{ $_.NameHost }} |
                ForEach-Object {{ @{{ nombre = $_.NameHost; ttl = $_.TTL }} }})
        }} catch {{
            $codigo = ($_.FullyQualifiedErrorId -split ',')[0]
            if ($codigo -notin @('DNS_ERROR_RCODE_NAME_ERROR', 'DNS_INFO_NO_RECORDS')) {{ throw }}
            $registros = @()
        }}
        ConvertTo-Json -InputObject $registros -Compress
    """)


def reconocimiento_pasivo(destino, interfaz, actor):
    mac, nombres, avisos = None, [], []
    try:
        mac = next((v.mac for v in leer_vecinos((interfaz,)) if v.ip == destino), None)
    except ErrorDiagnostico as error:
        db.registrar_incidente("reconocimiento_arp", actor, destino, error)
        avisos.append("ARP: consulta no disponible.")
    try:
        nombres = dns_cache(destino)
    except ErrorDiagnostico as error:
        db.registrar_incidente("reconocimiento_cache_dns", actor, destino, error)
        avisos.append("Caché DNS: consulta no disponible.")
    estado = ("Error" if len(avisos) == 2 else "Parcial" if avisos else
              "Con datos" if mac or nombres else "Sin datos")
    detalle = json.dumps({"mac_arp": mac, "nombres_cache": nombres, "avisos": avisos}, ensure_ascii=False)
    return mac, Etapa("Pasivo", estado, detalle)


def ip_util(ip, interfaz):
    red = interfaz.direccion.network
    return (ip in red and not (ip.is_multicast or ip.is_unspecified or ip.is_reserved or ip.is_loopback)
            and (red.prefixlen >= 31 or ip not in (red.network_address, red.broadcast_address)))


def seleccionar_destino(texto, interfaces):
    try:
        destino = IPv4Address(texto.strip())
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as ruta:
            ruta.connect((str(destino), 9))
            origen = IPv4Address(ruta.getsockname()[0])
    except (ValueError, OSError) as error:
        raise ErrorDiagnostico("Escribe una dirección IPv4 que Windows pueda alcanzar por la red local.") from error

    candidatas = [interfaz for interfaz in interfaces
                  if interfaz.direccion.ip == origen and ip_util(destino, interfaz)]
    if not candidatas:
        raise ErrorDiagnostico("La IPv4 debe pertenecer a una red directamente conectada a este equipo.")
    return destino, max(candidatas, key=lambda item: item.direccion.network.prefixlen)


def cuenta_activa(cursor, actor):
    cursor.execute("SELECT 1 FROM usuarios WHERE id = %s AND activo = TRUE", (actor,))
    if cursor.fetchone() is None:
        raise ErrorDiagnostico("Tu cuenta ya no está activa.")


@contextmanager
def transaccion(actor):
    with db.conectar(db.BASE_DATOS) as conexion, conexion.cursor() as cursor:
        conexion.begin()
        try:
            cuenta_activa(cursor, actor)
            yield cursor
            conexion.commit()
        except Exception:
            conexion.rollback()
            raise


def direccion_id(cursor, ip):
    cursor.execute(
        "INSERT INTO direcciones (ip) VALUES (%s) ON DUPLICATE KEY UPDATE id = LAST_INSERT_ID(id)",
        (str(ip),),
    )
    return cursor.lastrowid


def inventario(actor):
    interfaces = interfaces_windows()
    aviso = ""
    try:
        vecinos = leer_vecinos(interfaces)
    except ErrorDiagnostico as error:
        db.registrar_incidente("inventario_arp", actor, None, error)
        vecinos = []
        aviso = str(error)
    guardar_vecinos(actor, vecinos)
    return interfaces, vecinos, aviso


def guardar_vecinos(actor, vecinos, accion="actualizar_inventario"):
    with transaccion(actor) as cursor:
        for vecino in sorted(vecinos, key=lambda item: item.ip):
            identificador = direccion_id(cursor, vecino.ip)
            if not vecino.mac:
                continue
            cursor.execute(
                "INSERT INTO observaciones_red (direccion_id, red, mac, interfaz) "
                "VALUES (%s, %s, %s, %s) ON DUPLICATE KEY UPDATE "
                "ultima_vez = CURRENT_TIMESTAMP, interfaz = VALUES(interfaz)",
                (identificador, str(vecino.interfaz.direccion.network),
                 vecino.mac, vecino.interfaz.nombre),
            )
        db.auditar(cursor, actor, accion, 0, f"Dispositivos observados: {len(vecinos)}")


def alcance_descubrimiento(interfaz):
    red = interfaz.direccion.network
    if red.prefixlen < 24:
        red = IPv4Network(f"{interfaz.direccion.ip}/24", strict=False)
    if not any(red.subnet_of(privada) for privada in REDES_PRUEBA):
        raise ErrorDiagnostico("La búsqueda requiere una interfaz IPv4 de una red local privada.")
    return red


def vecinos_descubiertos(xml, interfaz, alcance):
    try:
        raiz = ElementTree.fromstring(xml)
    except ElementTree.ParseError as error:
        raise ErrorDiagnostico("Nmap entregó un informe de descubrimiento inválido.") from error
    final = raiz.find("runstats/finished")
    if raiz.tag != "nmaprun" or final is None or final.get("exit") != "success":
        raise ErrorDiagnostico("Nmap entregó un informe de descubrimiento incompleto.")
    vecinos = {}
    for host in raiz.findall("host"):
        if host.find("status[@state='up']") is None:
            continue
        direccion = host.find("address[@addrtype='ipv4']")
        if direccion is None:
            continue
        ip = IPv4Address(direccion.attrib["addr"])
        if ip not in alcance or ip == interfaz.direccion.ip or not ip_util(ip, interfaz):
            continue
        direccion_mac = host.find("address[@addrtype='mac']")
        mac = direccion_mac.get("addr", "").upper() if direccion_mac is not None else ""
        vecinos[ip] = Vecino(interfaz, ip, mac)
    return tuple(vecinos[ip] for ip in sorted(vecinos))


def descubrir(actor, interfaz, cancelar, informar):
    comprobar_prueba_local(actor, interfaz.direccion.ip)
    if interfaz not in interfaces_windows():
        raise ErrorDiagnostico("La interfaz cambió. Actualiza el inventario y vuelve a seleccionarla.")
    alcance = alcance_descubrimiento(interfaz)
    destino = next((ip for ip in alcance.hosts() if ip != interfaz.direccion.ip), None)
    if destino is None:
        raise ErrorDiagnostico("La interfaz no tiene otras IPv4 directamente conectadas.")
    _, seleccionada = seleccionar_destino(str(destino), (interfaz,))
    if seleccionada != interfaz:
        raise ErrorDiagnostico("Windows escogió otra interfaz para esta red.")
    nmap, version = verificar_nmap(actor)
    informar(f"{version}\nEjecutable: {nmap}\nDescubriendo dispositivos en {alcance} · {interfaz.nombre}")
    xml = ejecutar_nmap(
        [nmap, "-sn", "-PR", "-n", "-v", "--stats-every", "5s",
         "--max-rate", "30", str(alcance)],
        cancelar, informar,
    )
    if cancelar.is_set():
        raise ErrorDiagnostico("Búsqueda cancelada.")
    vecinos = vecinos_descubiertos(xml, interfaz, alcance)
    guardar_vecinos(actor, vecinos, "descubrir_dispositivos")
    return alcance, vecinos


def interpretar_xml(xml, destino):
    try:
        raiz = ElementTree.fromstring(xml)
    except ElementTree.ParseError as error:
        raise ErrorDiagnostico("Nmap entregó un informe XML inválido.") from error
    final = raiz.find("runstats/finished")
    if raiz.tag != "nmaprun" or final is None or final.get("exit") != "success":
        raise ErrorDiagnostico("Nmap entregó un informe incompleto.")
    puerto_abierto = []
    sistemas = []
    agrupados = []
    mac = None
    estado = "Sin respuesta"
    for host in raiz.findall("host"):
        if not any(item.get("addr") == str(destino) for item in host.findall("address")):
            continue
        estado_host = host.find("status")
        if estado_host is not None and estado_host.get("state") == "up":
            estado = "Respondió"
        direccion_mac = host.find("address[@addrtype='mac']")
        mac = direccion_mac.get("addr") if direccion_mac is not None else None
        for grupo in host.findall("ports/extraports"):
            agrupados.append((grupo.get("state"), grupo.get("count")))
        for puerto in host.findall("ports/port"):
            estado_puerto = puerto.find("state")
            if estado_puerto is None or estado_puerto.get("state") not in ("open", "open|filtered"):
                continue
            servicio = puerto.find("service")
            datos = servicio.attrib if servicio is not None else {}
            puerto_abierto.append((int(puerto.attrib["portid"]), puerto.attrib["protocol"],
                                   datos.get("name", ""), json.dumps(datos, ensure_ascii=False),
                                   estado_puerto.get("state")))
        for coincidencia in host.findall("os/osmatch"):
            sistemas.append({"nombre": coincidencia.get("name", ""),
                             "coincidencia": coincidencia.get("accuracy", ""),
                             "clases": [clase.attrib for clase in coincidencia.findall("osclass")]})
    return ResultadoNmap(estado, mac, puerto_abierto, sistemas, agrupados)


def encontrar_nmap():
    en_path = shutil.which("nmap.exe")
    if en_path:
        return en_path
    for variable in ("ProgramFiles(x86)", "ProgramFiles", "ProgramW6432"):
        directorio = os.getenv(variable)
        if directorio:
            ejecutable = Path(directorio) / "Nmap" / "nmap.exe"
            if ejecutable.is_file():
                return str(ejecutable)
    raise ErrorDiagnostico("Windows no encontró una instalación de Nmap.")


def verificar_nmap(actor):
    with transaccion(actor):
        pass
    ejecutable = encontrar_nmap()
    salida = ejecutar([ejecutable, "--version"], 10)
    texto = salida.stdout.decode("utf-8", errors="replace")
    version = next((linea for linea in texto.splitlines() if linea.startswith("Nmap version ")), "")
    if salida.returncode or not version:
        raise ErrorDiagnostico("El ejecutable encontrado no devolvió una versión válida de Nmap.")
    return ejecutable, version


def ejecutar_nmap(argumentos, cancelar, informar):
    """Emite las líneas reales de Nmap y conserva el XML en un archivo temporal."""
    with TemporaryDirectory(prefix="diagnostico-nmap-") as directorio:
        informe = Path(directorio) / "escaneo.xml"
        ejecutar_con_progreso([*argumentos[:-1], "-oX", str(informe), argumentos[-1]],
                              cancelar, informar)
        try:
            return informe.read_bytes()
        except OSError as error:
            raise ErrorDiagnostico("No se pudo leer el informe XML de Nmap.") from error


def ejecutar_con_progreso(argumentos, cancelar, informar):
    try:
        with subprocess.Popen(argumentos, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              text=True, encoding="utf-8", errors="replace",
                              creationflags=subprocess.CREATE_NO_WINDOW) as proceso:
            def leer_salida():
                for linea in proceso.stdout:
                    if linea.strip():
                        informar(linea.rstrip())

            lector = Thread(target=leer_salida, daemon=True)
            lector.start()
            limite = monotonic() + 3600
            try:
                while proceso.poll() is None:
                    if cancelar.wait(0.25):
                        raise ErrorDiagnostico("Escaneo cancelado.")
                    if monotonic() >= limite:
                        raise ErrorDiagnostico("El escaneo superó una hora.")
                if proceso.returncode:
                    raise ErrorDiagnostico("Nmap informó un error. Consulta la salida del proceso.")
            finally:
                if proceso.poll() is None:
                    proceso.kill()
                    proceso.wait()
                lector.join()
    except OSError as error:
        raise ErrorDiagnostico("Windows no pudo iniciar Nmap.") from error


def comprobar_prueba_local(actor, destino):
    if not any(destino in red for red in REDES_PRUEBA):
        raise ErrorDiagnostico("La prueba solo admite una IPv4 privada o de enlace local.")
    with transaccion(actor) as cursor:
        cursor.execute("SELECT rol_id FROM usuarios WHERE id = %s AND activo = TRUE", (actor,))
        if cursor.fetchone() != (db.ADMINISTRADOR,):
            raise ErrorDiagnostico("La prueba local requiere una cuenta de administrador activa.")


def escanear(actor, texto_ip, cancelar, informar, solo_pasivo=False, prueba_local=False):
    with transaccion(actor):
        pass
    interfaces = interfaces_windows()
    destino, interfaz = seleccionar_destino(texto_ip, interfaces)
    alcance = None
    if prueba_local:
        comprobar_prueba_local(actor, destino)
        informar("Prueba local · ejecución sin RoE registrado")
    else:
        try:
            alcance = activos.alcance_para(actor, destino, interfaz.direccion.network,
                                           None if solo_pasivo else activos.TECNICAS[0])
        except db.ErrorGestion as error:
            raise AlcanceRequerido(str(error)) from error
    if alcance:
        informar(f"Activo {alcance[3]} · RoE {alcance[1]}")
    informar(f"Destino: {destino} · Interfaz: {interfaz.nombre}")
    inicio = datetime.now(timezone.utc).replace(tzinfo=None)
    informar("[1/6] Reconocimiento pasivo" if not solo_pasivo else "Reconocimiento pasivo")
    mac, pasivo = reconocimiento_pasivo(destino, interfaz, actor)
    informar(f"Pasivo: {pasivo.estado}")
    etapas = [pasivo]
    if prueba_local:
        etapas.insert(0, Etapa("Prueba", "Local", "Ejecución de prueba local sin RoE registrado."))
    puertos = []
    xml_tcp = b""
    estado = f"Pasivo: {pasivo.estado}"
    if not solo_pasivo:
        def validar():
            if prueba_local:
                comprobar_prueba_local(actor, destino)
            else:
                comprobar_alcance(actor, destino, interfaz, alcance[0])

        xml_tcp, mac, hubo_respuesta = etapas_activas(
            actor, destino, interfaz, cancelar, informar, etapas, puertos, mac, validar
        )
        estado = ("Parcial" if any(etapa.estado in ("Error", "Omitida", "No identificado",
                                                   "Sin respuesta", "Parcial")
                                  for etapa in etapas) else "Completado")
        if not hubo_respuesta and not any(etapa.estado == "Error" for etapa in etapas):
            estado = "Sin respuesta"
    if cancelar.is_set():
        raise ErrorDiagnostico("Escaneo cancelado.")
    if prueba_local:
        estado = f"Prueba · {estado}"
    return guardar_escaneo(actor, destino, interfaz, inicio, estado, xml_tcp, mac, etapas, puertos,
                           alcance[0] if alcance else None)


def comprobar_alcance(actor, destino, interfaz, alcance_id):
    try:
        alcance = activos.alcance_para(actor, destino, interfaz.direccion.network, activos.TECNICAS[0])
    except db.ErrorGestion as error:
        raise ErrorDiagnostico(str(error)) from error
    if alcance[0] != alcance_id:
        raise ErrorDiagnostico("La autorización cambió durante el diagnóstico.")


def estados_tcp(xml, destino):
    raiz = ElementTree.fromstring(xml)
    for host in raiz.findall("host"):
        if host.find("status[@state='up']") is None or not any(
            direccion.get("addr") == str(destino) for direccion in host.findall("address")
        ):
            continue
        estados = {int(p.attrib["portid"]): p.find("state").get("state")
                   for p in host.findall("ports/port[@protocol='tcp']") if p.find("state") is not None}
        grupos = host.findall("ports/extraports")
        agrupado = None
        if len(grupos) == 1 and int(grupos[0].get("count", "0")) + len(estados) == 65535:
            agrupado = grupos[0].get("state")
        return estados, agrupado
    return {}, None


def consolidar_puertos(observados, tcp):
    elegidos = {}
    for fila in observados:
        clave = fila[:2]
        datos = json.loads(fila[3])
        peso = (fila[4] == "open", datos.get("method") == "probed", bool(datos.get("version")))
        if clave not in elegidos or peso > elegidos[clave][0]:
            elegidos[clave] = (peso, fila)
    for _, fila in elegidos.values():
        puerto, protocolo, servicio, detalle, estado = fila
        if protocolo == "tcp" and tcp:
            datos = json.loads(detalle)
            datos["observaciones_tcp"] = {
                METODOS_TCP[metodo][0]: exactos.get(puerto, agrupado) or "Sin dato concluyente"
                for metodo, (exactos, agrupado) in tcp.items()
            }
            detalle = json.dumps(datos, ensure_ascii=False)
        yield puerto, protocolo, servicio, detalle, estado


def etapas_activas(actor, destino, interfaz, cancelar, informar, etapas, puertos, mac, validar):
    if cancelar.is_set():
        raise ErrorDiagnostico("Escaneo cancelado.")
    validar()
    informar("[2/6] DNS · consulta PTR")
    consulta = {"consulta": destino.reverse_pointer, "ptr": []}
    try:
        consulta["ptr"] = dns_inverso(destino)
        estado = "Con PTR" if consulta["ptr"] else "Sin PTR"
    except ErrorDiagnostico as error:
        db.registrar_incidente("escaneo_dns", actor, destino, error)
        estado = "Error"
        consulta["error"] = str(error)
    etapas.append(Etapa("DNS", estado, json.dumps(consulta, ensure_ascii=False)))
    informar(f"DNS: {estado}")

    if cancelar.is_set():
        raise ErrorDiagnostico("Escaneo cancelado.")
    try:
        nmap, version = verificar_nmap(actor)
    except ErrorDiagnostico as error:
        db.registrar_incidente("verificar_nmap", actor, destino, error)
        informar(str(error))
        etapas.extend(Etapa(etapa, "Error", str(error)) for etapa in ("TCP", "TCP SYN", "UDP", "SO"))
        return b"", mac, False
    informar(version)
    informar(f"Ejecutable: {nmap}")
    comunes = ["-n", "-v", "--stats-every", "5s"]
    opciones_version = ["-sV"]
    opciones_udp = ["-sU", "-sV", "--top-ports", "1000"]
    hubo_respuesta = False
    xml_tcp = b""
    comparacion_tcp = dict.fromkeys(METODOS_TCP, ({}, None))
    for numero, nombre, opciones in (
        (3, "TCP", ["-sT", *opciones_version, "-p-"]),
        (4, "TCP SYN", ["-sS", *opciones_version, "-p-"]),
        (5, "UDP", opciones_udp), (6, "SO", None),
    ):
        if cancelar.is_set():
            raise ErrorDiagnostico("Escaneo cancelado.")
        validar()
        if nombre == "SO":
            abiertos_tcp = [f[0] for f in puertos if f[1] == "tcp" and f[4] == "open"]
            rango = ",".join(["1-1024", *(str(p) for p in abiertos_tcp if p > 1024)][:33])
            opciones = ["-sS", "-O", "--max-os-tries", "1", "-p", rango]
        informar(f"[{numero}/6] {nombre}")
        metodo = METODOS_TCP.get(nombre)
        if metodo:
            informar(f"Método TCP: {metodo[0]} ({metodo[1]})")
        try:
            xml = ejecutar_nmap([nmap, *opciones, *comunes, str(destino)], cancelar, informar)
            resultado = interpretar_xml(xml, destino)
        except ErrorDiagnostico as error:
            if cancelar.is_set():
                raise
            detalle = str(error)
            if nombre in ("TCP SYN", "UDP", "SO"):
                detalle += " Comprueba los permisos de Npcap."
            etapas.append(Etapa(nombre, "Error", detalle))
            db.registrar_incidente(f"escaneo_{nombre.lower()}", actor, destino, error)
            informar(detalle)
            continue
        mac = resultado.mac or mac
        hubo_respuesta |= resultado.estado == "Respondió"
        if nombre == "TCP":
            xml_tcp = xml
        if metodo:
            comparacion_tcp[nombre] = estados_tcp(xml, destino)
        if nombre == "SO":
            detalle = json.dumps(resultado.sistemas, ensure_ascii=False)
            estado = "Estimado" if resultado.sistemas else "No identificado"
            puertos.extend(puerto for puerto in resultado.puertos if puerto[4] == "open")
        else:
            puertos.extend(resultado.puertos)
            detalle = (f"Puertos TCP 1–65535. Método: {metodo[0]} ({metodo[1]})."
                       if metodo else "1 000 puertos UDP más comunes.")
            abiertos = sum(puerto[4] == "open" for puerto in resultado.puertos)
            dudosos = sum(puerto[4] == "open|filtered" for puerto in resultado.puertos)
            detalle += f" Abiertos confirmados: {abiertos}. Indeterminados listados: {dudosos}."
            if resultado.agrupados:
                detalle += " Estados agrupados por Nmap: " + ", ".join(
                    f"{cantidad} {estado_grupo}" for estado_grupo, cantidad in resultado.agrupados
                ) + "."
            estado = resultado.estado
        etapas.append(Etapa(nombre, estado, detalle, xml))
    if mac is None:
        try:
            mac = next((vecino.mac for vecino in leer_vecinos((interfaz,))
                        if vecino.ip == destino and vecino.interfaz == interfaz), None)
        except ErrorDiagnostico as error:
            db.registrar_incidente("escaneo_arp", actor, destino, error)
    puertos[:] = consolidar_puertos(puertos, comparacion_tcp)
    return xml_tcp, mac, hubo_respuesta


def guardar_escaneo(actor, destino, interfaz, inicio, estado, xml_tcp, mac, etapas, puertos,
                    alcance_id=None, red_importada=None):
    alcance_red = str(interfaz.direccion.network) if interfaz else red_importada
    ip_local = str(interfaz.direccion.ip) if interfaz else ""
    origen = interfaz.nombre if interfaz else "Archivo importado"
    with transaccion(actor) as cursor:
        cursor.execute(
            "INSERT INTO escaneos (direccion_id, usuario_id, red, ip_local, interfaz, mac, "
            "resultado, xml_nmap, iniciado_en) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (direccion_id(cursor, destino), actor, alcance_red, ip_local, origen, mac, estado, xml_tcp, inicio),
        )
        identificador = cursor.lastrowid
        if alcance_id is not None:
            cursor.execute(
                "INSERT INTO escaneos_activo (escaneo_id,alcance_id) VALUES (%s,%s)",
                (identificador, alcance_id),
            )
        cursor.executemany(
            "INSERT INTO etapas_escaneo (escaneo_id, etapa, resultado, detalle, xml_nmap) "
            "VALUES (%s, %s, %s, %s, %s)",
            [(identificador, *etapa) for etapa in etapas],
        )
        if puertos:
            cursor.executemany(
                "INSERT INTO puertos_escaneados (escaneo_id, puerto, protocolo, servicio, detalles, estado) "
                "VALUES (%s, %s, %s, %s, %s, %s)",
                [(identificador, *puerto) for puerto in puertos],
            )
        db.auditar(cursor, actor, "guardar_diagnostico", identificador,
                   f"IPv4 {destino} · Red {alcance_red} · {estado}")
    return identificador


def historial(actor, ip=""):
    try:
        ip = str(IPv4Address(ip.strip())) if ip.strip() else None
    except ValueError as error:
        raise ErrorDiagnostico("Escribe una IPv4 para consultar su historial.") from error
    with transaccion(actor) as cursor:
        cursor.execute(
            "SELECT e.id, e.iniciado_en, e.red, e.mac, e.resultado, "
            "(SELECT COUNT(*) FROM puertos_escaneados p WHERE p.escaneo_id = e.id AND p.estado = 'open') "
            ", d.ip "
            "FROM escaneos e JOIN direcciones d ON d.id = e.direccion_id "
            "WHERE (%s IS NULL OR d.ip = %s) ORDER BY e.iniciado_en DESC, e.id DESC", (ip, ip),
        )
        return cursor.fetchall()


def cargar_puertos(cursor, escaneo):
    cursor.execute(
        "SELECT puerto, protocolo, servicio, detalles, estado FROM puertos_escaneados "
        "WHERE escaneo_id = %s ORDER BY protocolo, puerto", (escaneo,),
    )
    return cursor.fetchall()


def datos_informe(actor, escaneo):
    with transaccion(actor) as cursor:
        cursor.execute(
            "SELECT d.ip, e.red, e.ip_local, e.interfaz, e.mac, e.iniciado_en, e.resultado, u.usuario, "
            "i.codigo, a.roe "
            "FROM escaneos e JOIN direcciones d ON d.id = e.direccion_id "
            "JOIN usuarios u ON u.id = e.usuario_id "
            "LEFT JOIN escaneos_activo v ON v.escaneo_id=e.id "
            "LEFT JOIN alcances_activo a ON a.id=v.alcance_id LEFT JOIN activos i ON i.id=a.activo_id "
            "WHERE e.id = %s", (escaneo,),
        )
        fila = cursor.fetchone()
        if fila is None:
            raise ErrorDiagnostico("No se encontró el escaneo.")
        cursor.execute(
            "SELECT etapa, resultado, detalle FROM etapas_escaneo WHERE escaneo_id = %s "
            "ORDER BY FIELD(etapa, 'Prueba', 'Pasivo', 'DNS', 'TCP', 'TCP SYN', 'UDP', 'SO')", (escaneo,),
        )
        etapas = cursor.fetchall()
        if not etapas:
            etapas = (("TCP", fila[6], "Escaneo TCP anterior a la incorporación de UDP y SO."),)
        return fila, etapas, cargar_puertos(cursor, escaneo)


def evidencias(actor, escaneo):
    with transaccion(actor) as cursor:
        cursor.execute("SELECT xml_nmap FROM escaneos WHERE id = %s", (escaneo,))
        fila = cursor.fetchone()
        if fila is None:
            raise ErrorDiagnostico("No se encontró el escaneo.")
        cursor.execute(
            "SELECT etapa, xml_nmap FROM etapas_escaneo WHERE escaneo_id = %s AND xml_nmap IS NOT NULL",
            (escaneo,),
        )
        archivos = cursor.fetchall() or ((("TCP", fila[0]),) if fila[0] else ())
        cursor.execute(
            "SELECT etapa, resultado, detalle FROM etapas_escaneo "
            "WHERE escaneo_id = %s AND etapa IN ('Pasivo', 'DNS')", (escaneo,),
        )
        reconocimiento = {
            etapa: {"resultado": estado, "datos": json.loads(detalle)}
            for etapa, estado, detalle in cursor.fetchall()
        }
    if not archivos and not reconocimiento:
        raise ErrorDiagnostico("El escaneo no tiene evidencias disponibles.")
    contenido = BytesIO()
    with ZipFile(contenido, "w", ZIP_DEFLATED) as zip_xml:
        for nombre, xml in archivos:
            zip_xml.writestr(f"{nombre}.xml", xml)
        if reconocimiento:
            zip_xml.writestr("reconocimiento.json", json.dumps(reconocimiento, ensure_ascii=False, indent=2))
    return contenido.getvalue()
