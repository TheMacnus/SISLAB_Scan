from getpass import getpass
from hashlib import sha256
from ipaddress import IPv4Address
import os
from pathlib import Path
import shutil
import ssl
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep.\iniciar.cmd --restablecer-clave-portal
from urllib.request import HTTPSHandler, ProxyHandler, Request, build_opener

import pymysql

import base_datos as db
from diagnostico import ErrorDiagnostico, REDES_PRUEBA, interfaces_windows


CARPETA = Path(__file__).resolve().parent
PUERTO_HTTPS = 8443
USUARIO_PORTAL = "diagnostico_portal"


def seleccionar_ip():
    disponibles = sorted({i.direccion.ip for i in interfaces_windows()
                          if any(i.direccion.ip in red for red in REDES_PRUEBA[:3])})
    if not disponibles:
        raise ErrorDiagnostico("Conecta este equipo a una red local privada.")
    if len(disponibles) == 1:
        return disponibles[0]
    print("Direcciones de este equipo en la red local:")
    for numero, ip in enumerate(disponibles, 1):
        print(f"  {numero}. {ip}")
    opcion = input("Número de la red que usarán tus compañeros: ").strip()
    if not opcion.isascii() or not opcion.isdigit() or not 1 <= int(opcion) <= len(disponibles):
        raise ErrorDiagnostico("Selecciona un número de la lista.")
    return disponibles[int(opcion) - 1]


def preparar_cuenta(restablecer=False):
    if not db.inicializar():
        raise ErrorDiagnostico("Crea primero el administrador con iniciar.cmd --crear-admin.")
    with db.conectar(db.BASE_DATOS) as conexion, conexion.cursor() as cursor:
        cursor.execute("SELECT Host FROM mysql.user WHERE User=%s AND Host IN ('127.0.0.1','localhost')",
                       (USUARIO_PORTAL,))
        existentes = {fila[0] for fila in cursor.fetchall()}
        if restablecer or not existentes:
            clave = getpass("Elige una contraseña de al menos 16 caracteres para la cuenta de MariaDB del portal: ")
            if not 16 <= len(clave) <= 128 or clave != getpass("Confirma la contraseña de MariaDB del portal: "):
                raise ErrorDiagnostico("Las contraseñas deben coincidir y tener entre 16 y 128 caracteres.")
        for host in ("127.0.0.1", "localhost"):
            cuenta = (USUARIO_PORTAL, host)
            if host not in existentes:
                if existentes and not restablecer:
                    continue
                cursor.execute("CREATE USER IF NOT EXISTS %s@%s IDENTIFIED BY %s", (*cuenta, clave))
            if restablecer:
                cursor.execute("ALTER USER %s@%s IDENTIFIED BY %s", (*cuenta, clave))
            cursor.execute("GRANT SELECT ON diagnostico_vuln.* TO %s@%s", cuenta)
            cursor.execute("GRANT INSERT, UPDATE ON diagnostico_vuln.hallazgos TO %s@%s", cuenta)
            cursor.execute("GRANT INSERT ON diagnostico_vuln.auditoria TO %s@%s", cuenta)
    print("Contraseña de servicio restablecida." if restablecer else
          "Cuenta de servicio preparada. Si ya existía, conserva su contraseña anterior.")


def configuracion_caddy(ip):
    if not isinstance(ip, IPv4Address):
        raise ValueError("La configuración requiere una dirección IPv4.")
    return (
        "{\n\tauto_https disable_redirects\n\tskip_install_trust\n\tadmin off\n\tpersist_config off\n}\n\n"
        f"https://{ip}:{PUERTO_HTTPS} {{\n"
        f"\tbind {ip}\n"
        "\ttls internal\n\treverse_proxy 127.0.0.1:8080\n}\n"
    )


def esperar(proceso, comprobacion, mensaje):
    limite = monotonic() + 15
    while monotonic() < limite and proceso.poll() is None:
        try:
            comprobacion()
            return
        except OSError:
            sleep(0.25)
    raise ErrorDiagnostico(mensaje)


def verificar_backend(ip):
    solicitud = Request("http://127.0.0.1:8080/ingresar", headers={"Host": f"{ip}:{PUERTO_HTTPS}"})
    with build_opener(ProxyHandler({})).open(solicitud, timeout=1) as respuesta:
        if respuesta.status != 200:
            raise OSError("El portal no respondió.")


def certificado_publico():
    data = os.getenv("XDG_DATA_HOME")
    carpeta = Path(data) / "caddy" if data else Path(os.environ["APPDATA"]) / "Caddy"
    return carpeta / "pki" / "authorities" / "local" / "root.crt"


def verificar_https(origen, certificado):
    contexto = ssl.create_default_context(cafile=str(certificado))
    cliente = build_opener(ProxyHandler({}), HTTPSHandler(context=contexto))
    with cliente.open(f"{origen}/ingresar", timeout=1) as respuesta:
        if respuesta.status != 200:
            raise OSError("El portal HTTPS no respondió.")


def iniciar_portal():
    local = CARPETA / ".venv" / "tools" / "caddy.exe"
    caddy = str(local) if local.is_file() else shutil.which("caddy.exe")
    if not caddy:
        raise ErrorDiagnostico("Instala Caddy y agrega caddy.exe al PATH. Después vuelve a ejecutar este comando.")
    ip = seleccionar_ip()
    origen = f"https://{ip}:{PUERTO_HTTPS}"
    clave = getpass("Contraseña de MariaDB de la cuenta diagnostico_portal: ")
    if not clave:
        raise ErrorDiagnostico("Escribe la contraseña de diagnostico_portal para iniciar el portal.")
    entorno = os.environ.copy()
    entorno.update(
        DIAGNOSTICO_PORTAL_ORIGEN=origen,
        DIAGNOSTICO_DB_HOST="127.0.0.1",
        DIAGNOSTICO_DB_USER=USUARIO_PORTAL,
        DIAGNOSTICO_DB_PASSWORD=clave,
    )
    procesos = []
    with TemporaryDirectory(prefix="diagnostico-portal-") as directorio:
        config = Path(directorio) / "Caddyfile"
        config.write_text(configuracion_caddy(ip), encoding="utf-8")
        try:
            backend = subprocess.Popen([sys.executable, str(CARPETA / "servidor.py")], env=entorno)
            procesos.append(backend)
            esperar(backend, lambda: verificar_backend(ip), "No inició el portal. Revisa MySQL y la cuenta del portal.")
            entorno_caddy = {k: v for k, v in os.environ.items() if k.upper() != "DIAGNOSTICO_DB_PASSWORD"}
            proxy = subprocess.Popen([caddy, "run", "--config", str(config), "--adapter", "caddyfile"],
                                     env=entorno_caddy)
            procesos.append(proxy)
            certificado = certificado_publico()
            esperar(proxy, lambda: verificar_https(origen, certificado), "No se pudo verificar el portal HTTPS.")
            huella = sha256(ssl.PEM_cert_to_DER_cert(certificado.read_text(encoding="ascii"))).hexdigest().upper()
            mensaje = f"Comparte este enlace de inicio de sesión: {origen}/ingresar"
            print(f"\n{mensaje}\nCertificado público: {certificado}\nHuella SHA-256: {huella}\n"
                  "Mantén esta consola abierta. Ctrl+C detiene el portal.\n", flush=True)
            while all(proceso.poll() is None for proceso in procesos):
                sleep(0.5)
            raise ErrorDiagnostico("El portal o Caddy se detuvo.")
        finally:
            for proceso in reversed(procesos):
                if proceso.poll() is None:
                    proceso.terminate()
                    try:
                        proceso.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        proceso.kill()
                        proceso.wait()


def principal():
    if not sys.stdin.isatty():
        print("Ejecuta el comando en una consola interactiva.")
        return 1
    try:
        if sys.argv[1:] == ["--preparar"]:
            preparar_cuenta()
        elif sys.argv[1:] == ["--restablecer"]:
            preparar_cuenta(restablecer=True)
        else:
            iniciar_portal()
    except KeyboardInterrupt:
        return 0
    except ErrorDiagnostico as error:
        print(error)
        return 1
    except (pymysql.MySQLError, OSError, ValueError, RuntimeError) as error:
        db.registrar_incidente("compartir_portal", None, None, error)
        print("No se pudo completar la operación. Revisa XAMPP e incidentes.log.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(principal())
