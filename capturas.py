from collections import Counter
import json
import os
from pathlib import Path
import shutil

import base_datos as db
from diagnostico import ErrorDiagnostico, ejecutar, transaccion


PROTOCOLOS_TEXTO_CLARO = {"http", "ftp", "telnet"}
CAMPOS = ("frame.len", "frame.protocols", "ip.src", "ip.dst", "ipv6.src", "ipv6.dst")


def buscar_tshark():
    for variable in ("ProgramFiles", "ProgramFiles(x86)", "ProgramW6432"):
        directorio = os.getenv(variable)
        if directorio:
            ruta = Path(directorio) / "Wireshark" / "tshark.exe"
            if ruta.is_file():
                return str(ruta)
    ejecutable = shutil.which("tshark.exe")
    if not ejecutable:
        raise ErrorDiagnostico("Instala Wireshark con el componente TShark para importar capturas.")
    return ejecutable


def resumir(salida):
    protocolos, ips, texto_claro = Counter(), Counter(), Counter()
    paquetes = bytes_trafico = 0
    for linea in salida.decode("utf-8", errors="replace").splitlines():
        campos = linea.split("\t")
        if len(campos) != len(CAMPOS) or not campos[0].isdigit():
            raise ErrorDiagnostico("TShark devolvió un resumen de captura ilegible.")
        longitud, capas, *direcciones = campos
        paquetes += 1
        bytes_trafico += int(longitud)
        capas = set(filter(None, capas.split(":")))
        protocolos.update(capas)
        texto_claro.update(capas & PROTOCOLOS_TEXTO_CLARO)
        ips.update(set(filter(None, direcciones)))
    return paquetes, bytes_trafico, {
        "protocolos": dict(protocolos.most_common()),
        "ips": ips.most_common(25),
        "texto_claro": dict(texto_claro),
    }


def importar(actor, archivo):
    with transaccion(actor):
        pass
    ruta = Path(archivo).resolve()
    try:
        if ruta.suffix.lower() not in (".pcap", ".pcapng", ".cap") or not ruta.is_file():
            raise ErrorDiagnostico("Selecciona una captura PCAP, PCAPNG o CAP.")
        if ruta.stat().st_size > 25 * 1024 * 1024:
            raise ErrorDiagnostico("Selecciona una captura de hasta 25 MiB.")
    except OSError as error:
        raise ErrorDiagnostico("No se pudo leer el archivo de captura.") from error
    argumentos = [buscar_tshark(), "-n", "-r", str(ruta), "-T", "fields", "-E", "occurrence=f"]
    for campo in CAMPOS:
        argumentos.extend(("-e", campo))
    salida = ejecutar(argumentos, 90)
    if salida.returncode:
        raise ErrorDiagnostico("TShark no pudo leer la captura. Comprueba que pueda abrirse en Wireshark.")
    paquetes, bytes_trafico, resumen = resumir(salida.stdout)
    with transaccion(actor) as cursor:
        cursor.execute(
            "INSERT INTO capturas_wireshark (usuario_id, archivo, paquetes, bytes_trafico, resumen) "
            "VALUES (%s,%s,%s,%s,%s)",
            (actor, ruta.name, paquetes, bytes_trafico, json.dumps(resumen, ensure_ascii=False)),
        )
        identificador = cursor.lastrowid
        db.auditar(cursor, actor, "importar_wireshark", identificador,
                   f"Archivo: {ruta.name} · Paquetes: {paquetes}")
        return identificador
