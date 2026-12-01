import hashlib
import hmac
import logging
import os
import secrets
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

import pymysql


BASE_DATOS = "diagnostico_vuln"
ITERACIONES = 600_000
ADMINISTRADOR = 1
OPERADOR = 2


class ErrorGestion(RuntimeError):
    pass


class UsuarioDuplicado(ErrorGestion):
    pass


def registrar_incidente(operacion, actor, objetivo, error):
    codigo = error.args[0] if isinstance(error, pymysql.MySQLError) else type(error).__name__
    motivo = f" motivo={error}" if isinstance(error, ErrorGestion) else ""
    try:
        with Path(__file__).with_name("incidentes.log").open("a", encoding="utf-8") as archivo:
            archivo.write(
                f"{datetime.now(timezone.utc).isoformat()} operación={operacion} "
                f"actor={actor} objetivo={objetivo} error={codigo}{motivo}\n"
            )
    except OSError:
        logging.error("Incidente %s, código %s. No se pudo escribir incidentes.log.",
                      operacion, codigo)

TABLAS = {
    "roles": """
        CREATE TABLE IF NOT EXISTS roles (
            id INT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
            nombre VARCHAR(64) NOT NULL UNIQUE
        ) ENGINE=InnoDB
    """,
    "usuarios": """
        CREATE TABLE IF NOT EXISTS usuarios (
            id INT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
            usuario VARCHAR(64) NOT NULL UNIQUE,
            sal BINARY(16) NOT NULL,
            clave_hash BINARY(32) NOT NULL,
            iteraciones INT UNSIGNED NOT NULL,
            creado_en TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
        ) ENGINE=InnoDB
    """,
    "auditoria": """
        CREATE TABLE IF NOT EXISTS auditoria (
            id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
            actor_id INT UNSIGNED NOT NULL,
            accion VARCHAR(40) NOT NULL,
            objetivo_id INT UNSIGNED NOT NULL,
            detalle TEXT NOT NULL,
            creado_en TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
        ) ENGINE=InnoDB
    """,
    "direcciones": """
        CREATE TABLE IF NOT EXISTS direcciones (
            id INT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
            ip VARCHAR(15) NOT NULL UNIQUE
        ) ENGINE=InnoDB
    """,
    "observaciones_red": """
        CREATE TABLE IF NOT EXISTS observaciones_red (
            direccion_id INT UNSIGNED NOT NULL,
            red VARCHAR(18) NOT NULL,
            mac CHAR(17) NOT NULL,
            interfaz VARCHAR(255) NOT NULL,
            ultima_vez TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (direccion_id, red, mac),
            FOREIGN KEY (direccion_id) REFERENCES direcciones(id)
        ) ENGINE=InnoDB
    """,
    "escaneos": """
        CREATE TABLE IF NOT EXISTS escaneos (
            id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
            direccion_id INT UNSIGNED NOT NULL,
            usuario_id INT UNSIGNED NOT NULL,
            red VARCHAR(18) NOT NULL,
            ip_local VARCHAR(15) NOT NULL,
            interfaz VARCHAR(255) NOT NULL,
            mac CHAR(17),
            resultado VARCHAR(32) NOT NULL,
            xml_nmap LONGBLOB NOT NULL,
            iniciado_en DATETIME NOT NULL,
            guardado_en TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            INDEX (direccion_id, id),
            FOREIGN KEY (direccion_id) REFERENCES direcciones(id),
            FOREIGN KEY (usuario_id) REFERENCES usuarios(id)
        ) ENGINE=InnoDB
    """,
    "puertos_escaneados": """
        CREATE TABLE IF NOT EXISTS puertos_escaneados (
            escaneo_id BIGINT UNSIGNED NOT NULL,
            puerto SMALLINT UNSIGNED NOT NULL,
            protocolo VARCHAR(8) NOT NULL,
            servicio VARCHAR(255) NOT NULL,
            detalles TEXT NOT NULL,
            estado VARCHAR(20) NOT NULL DEFAULT 'open',
            PRIMARY KEY (escaneo_id, protocolo, puerto),
            FOREIGN KEY (escaneo_id) REFERENCES escaneos(id)
        ) ENGINE=InnoDB
    """,
    "etapas_escaneo": """
        CREATE TABLE IF NOT EXISTS etapas_escaneo (
            escaneo_id BIGINT UNSIGNED NOT NULL,
            etapa VARCHAR(12) NOT NULL,
            resultado VARCHAR(32) NOT NULL,
            detalle TEXT NOT NULL,
            xml_nmap LONGBLOB,
            PRIMARY KEY (escaneo_id, etapa),
            FOREIGN KEY (escaneo_id) REFERENCES escaneos(id)
        ) ENGINE=InnoDB
    """,
    "activos": """
        CREATE TABLE IF NOT EXISTS activos (
            id INT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
            codigo VARCHAR(40) NOT NULL UNIQUE,
            nombre VARCHAR(120) NOT NULL,
            tipo VARCHAR(40) NOT NULL,
            dependencia VARCHAR(120) NOT NULL,
            responsable VARCHAR(120) NOT NULL,
            responsable_id INT UNSIGNED,
            ipv4 VARCHAR(15),
            criticidad VARCHAR(16) NOT NULL,
            referencia VARCHAR(255) NOT NULL,
            activo BOOLEAN NOT NULL DEFAULT TRUE,
            FOREIGN KEY (responsable_id) REFERENCES usuarios(id)
        ) ENGINE=InnoDB
    """,
    "documentos_roe": """
        CREATE TABLE IF NOT EXISTS documentos_roe (
            id INT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
            sede VARCHAR(120) NOT NULL,
            referencia VARCHAR(120) NOT NULL,
            creado_por INT UNSIGNED NOT NULL,
            FOREIGN KEY (creado_por) REFERENCES usuarios(id)
        ) ENGINE=InnoDB
    """,
    "documentos_roe_activos": """
        CREATE TABLE IF NOT EXISTS documentos_roe_activos (
            roe_id INT UNSIGNED NOT NULL,
            activo_id INT UNSIGNED NOT NULL,
            PRIMARY KEY (roe_id, activo_id),
            FOREIGN KEY (roe_id) REFERENCES documentos_roe(id),
            FOREIGN KEY (activo_id) REFERENCES activos(id)
        ) ENGINE=InnoDB
    """,
    "alcances_activo": """
        CREATE TABLE IF NOT EXISTS alcances_activo (
            id INT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
            activo_id INT UNSIGNED NOT NULL,
            ip VARCHAR(15) NOT NULL,
            red VARCHAR(18) NOT NULL,
            roe VARCHAR(120) NOT NULL,
            roe_id INT UNSIGNED,
            aprobador VARCHAR(120) NOT NULL,
            desde DATE NOT NULL,
            hasta DATE NOT NULL,
            tecnicas VARCHAR(255) NOT NULL,
            limites VARCHAR(255) NOT NULL,
            registrado_por INT UNSIGNED NOT NULL,
            revocado BOOLEAN NOT NULL DEFAULT FALSE,
            INDEX (ip, red, revocado, desde, hasta),
            FOREIGN KEY (activo_id) REFERENCES activos(id),
            FOREIGN KEY (roe_id) REFERENCES documentos_roe(id),
            FOREIGN KEY (registrado_por) REFERENCES usuarios(id)
        ) ENGINE=InnoDB
    """,
    "escaneos_activo": """
        CREATE TABLE IF NOT EXISTS escaneos_activo (
            escaneo_id BIGINT UNSIGNED PRIMARY KEY,
            alcance_id INT UNSIGNED NOT NULL,
            FOREIGN KEY (escaneo_id) REFERENCES escaneos(id),
            FOREIGN KEY (alcance_id) REFERENCES alcances_activo(id)
        ) ENGINE=InnoDB
    """,
    "capturas_wireshark": """
        CREATE TABLE IF NOT EXISTS capturas_wireshark (
            id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
            usuario_id INT UNSIGNED NOT NULL,
            archivo VARCHAR(255) NOT NULL,
            paquetes INT UNSIGNED NOT NULL,
            bytes_trafico BIGINT UNSIGNED NOT NULL,
            resumen MEDIUMTEXT NOT NULL,
            importado_en TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (usuario_id) REFERENCES usuarios(id)
        ) ENGINE=InnoDB
    """,
    "hallazgos": """
        CREATE TABLE IF NOT EXISTS hallazgos (
            id INT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
            activo_id INT UNSIGNED NOT NULL,
            titulo VARCHAR(120) NOT NULL,
            cve VARCHAR(32) NOT NULL,
            cvss DECIMAL(3,1),
            evidencia VARCHAR(1000) NOT NULL,
            estado VARCHAR(20) NOT NULL,
            severidad_manual VARCHAR(20),
            motivo VARCHAR(500) NOT NULL,
            FOREIGN KEY (activo_id) REFERENCES activos(id)
        ) ENGINE=InnoDB
    """,
    "solicitudes_diagnostico": """
        CREATE TABLE IF NOT EXISTS solicitudes_diagnostico (
            id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
            activo_id INT UNSIGNED NOT NULL,
            solicitante_id INT UNSIGNED NOT NULL,
            motivo VARCHAR(600) NOT NULL,
            estado VARCHAR(20) NOT NULL DEFAULT 'Pendiente',
            alcance_id INT UNSIGNED,
            revisor_id INT UNSIGNED,
            decision VARCHAR(600) NOT NULL DEFAULT '',
            revisado_utc DATETIME,
            escaneo_id BIGINT UNSIGNED UNIQUE,
            creado_utc DATETIME NOT NULL,
            FOREIGN KEY (activo_id) REFERENCES activos(id),
            FOREIGN KEY (solicitante_id) REFERENCES usuarios(id),
            FOREIGN KEY (revisor_id) REFERENCES usuarios(id),
            FOREIGN KEY (alcance_id) REFERENCES alcances_activo(id),
            FOREIGN KEY (escaneo_id) REFERENCES escaneos(id)
        ) ENGINE=InnoDB
    """,
}


def conectar(base=None):
    return pymysql.connect(
        host=os.getenv("DIAGNOSTICO_DB_HOST", "127.0.0.1"),
        port=int(os.getenv("DIAGNOSTICO_DB_PORT", "3306")),
        user=os.getenv("DIAGNOSTICO_DB_USER", "root"),
        password=os.getenv("DIAGNOSTICO_DB_PASSWORD", ""),
        database=base,
        charset="utf8mb4",
        binary_prefix=True,
        autocommit=True,
        connect_timeout=4,
        read_timeout=5,
        write_timeout=5,
    )


def inicializar():
    """Crea el esquema si falta y devuelve si ya hay una cuenta."""
    with conectar() as conexion, conexion.cursor() as cursor:
        cursor.execute(
            "CREATE DATABASE IF NOT EXISTS diagnostico_vuln "
            "CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
        )
        conexion.select_db(BASE_DATOS)
        cursor.execute("SELECT GET_LOCK('diagnostico_vuln.esquema', 4)")
        if cursor.fetchone()[0] != 1:
            raise RuntimeError("No se pudo bloquear el esquema")
        try:
            for sql in TABLAS.values():
                cursor.execute(sql)
            cursor.execute(
                "INSERT INTO roles (id, nombre) VALUES (1, 'Administrador'), (2, 'Operador') "
                "ON DUPLICATE KEY UPDATE id = id"
            )
            cursor.execute("SHOW COLUMNS FROM usuarios")
            columnas = {fila[0] for fila in cursor.fetchall()}
            if "rol_id" not in columnas:
                cursor.execute(
                    "ALTER TABLE usuarios ADD COLUMN rol_id INT UNSIGNED NULL, "
                    "ADD FOREIGN KEY (rol_id) REFERENCES roles(id)"
                )
            if "activo" not in columnas:
                cursor.execute("ALTER TABLE usuarios ADD COLUMN activo BOOLEAN NOT NULL DEFAULT TRUE")
            cursor.execute("SHOW COLUMNS FROM puertos_escaneados LIKE 'estado'")
            if cursor.fetchone() is None:
                cursor.execute(
                    "ALTER TABLE puertos_escaneados ADD COLUMN estado VARCHAR(20) NOT NULL DEFAULT 'open'"
                )
            cursor.execute("SHOW COLUMNS FROM auditoria LIKE 'detalle'")
            if cursor.fetchone()[1] == "varchar(255)":
                cursor.execute("ALTER TABLE auditoria MODIFY detalle TEXT NOT NULL")
            cursor.execute("SHOW COLUMNS FROM auditoria LIKE 'objetivo_id'")
            if not cursor.fetchone()[1].startswith("bigint"):
                cursor.execute("ALTER TABLE auditoria MODIFY objetivo_id BIGINT UNSIGNED NOT NULL")
            cursor.execute("SHOW COLUMNS FROM activos LIKE 'responsable_id'")
            if cursor.fetchone() is None:
                cursor.execute("ALTER TABLE activos ADD responsable_id INT UNSIGNED, "
                               "ADD FOREIGN KEY (responsable_id) REFERENCES usuarios(id)")
            cursor.execute("SHOW COLUMNS FROM activos LIKE 'ipv4'")
            if cursor.fetchone() is None:
                cursor.execute("ALTER TABLE activos ADD ipv4 VARCHAR(15)")
            cursor.execute("SHOW COLUMNS FROM alcances_activo LIKE 'roe_id'")
            if cursor.fetchone() is None:
                cursor.execute("ALTER TABLE alcances_activo ADD roe_id INT UNSIGNED, "
                               "ADD FOREIGN KEY (roe_id) REFERENCES documentos_roe(id)")
            cursor.execute(
                "UPDATE usuarios SET rol_id = CASE WHEN id = 1 THEN %s ELSE %s END "
                "WHERE rol_id IS NULL", (ADMINISTRADOR, OPERADOR)
            )
            cursor.execute("SELECT 1 FROM usuarios LIMIT 1")
            return cursor.fetchone() is not None
        finally:
            cursor.execute("SELECT RELEASE_LOCK('diagnostico_vuln.esquema')")


def derivar_clave(clave, sal, iteraciones):
    return hashlib.pbkdf2_hmac("sha256", clave.encode("utf-8"), sal, iteraciones)


def crear_primera_cuenta(usuario, clave):
    sal = secrets.token_bytes(16)
    clave_hash = derivar_clave(clave, sal, ITERACIONES)
    with conectar(BASE_DATOS) as conexion, conexion.cursor() as cursor:
        conexion.begin()
        try:
            cursor.execute(
                "INSERT INTO usuarios (id, usuario, sal, clave_hash, iteraciones, rol_id) "
                "SELECT 1, %s, %s, %s, %s, %s "
                "WHERE NOT EXISTS (SELECT 1 FROM usuarios)",
                (usuario, sal, clave_hash, ITERACIONES, ADMINISTRADOR),
            )
            creada = cursor.rowcount == 1
            if creada:
                auditar(cursor, 1, "crear_cuenta_inicial", 1, "Administrador inicial")
            conexion.commit()
        except pymysql.err.IntegrityError as error:
            conexion.rollback()
            if error.args[0] != 1062:
                raise
            return False
        return creada


def autenticar(usuario, clave):
    with conectar(BASE_DATOS) as conexion, conexion.cursor() as cursor:
        cursor.execute(
            "SELECT id, usuario, sal, clave_hash, iteraciones, rol_id FROM usuarios "
            "WHERE usuario = %s AND activo = TRUE",
            (usuario,),
        )
        cuenta = cursor.fetchone()

    if cuenta is None:
        derivar_clave(clave, bytes(16), ITERACIONES)
        return None
    cuenta_id, nombre, sal, clave_hash, iteraciones, rol_id = cuenta
    hash_ingresado = derivar_clave(clave, sal, iteraciones)
    if not hmac.compare_digest(hash_ingresado, clave_hash):
        registrar_incidente("inicio_sesion_rechazado", cuenta_id, None, ErrorGestion("Credenciales incorrectas."))
        return None
    registrar_evento(cuenta_id, "inicio_sesion", cuenta_id, "Sesión autenticada")
    return cuenta_id, nombre, rol_id


@contextmanager
def gestion(actor, operacion, objetivo=None):
    try:
        with conectar(BASE_DATOS) as conexion, conexion.cursor() as cursor:
            conexion.begin()
            try:
                # Serializa las operaciones administrativas, incluso entre procesos.
                cursor.execute("SELECT id FROM roles WHERE id = %s FOR UPDATE", (ADMINISTRADOR,))
                cursor.execute(
                    "SELECT 1 FROM usuarios WHERE id = %s AND rol_id = %s AND activo = TRUE",
                    (actor, ADMINISTRADOR),
                )
                if cursor.fetchone() is None:
                    raise ErrorGestion("Se requiere una cuenta de administrador activa.")
                yield cursor
                conexion.commit()
            except Exception:
                conexion.rollback()
                raise
    except (pymysql.MySQLError, ErrorGestion, ValueError) as error:
        registrar_incidente(operacion, actor, objetivo, error)
        if isinstance(error, pymysql.err.IntegrityError) and error.args[0] == 1062:
            if operacion == "crear_usuario":
                raise UsuarioDuplicado("Ese usuario ya existe. Elige otro nombre.") from error
            if operacion == "guardar_rol":
                raise ErrorGestion("Ese rol ya existe. Elige otro nombre.") from error
            if operacion == "guardar_activo":
                raise ErrorGestion("Ese código de inventario ya existe.") from error
        raise


def listar_gestion(actor):
    with gestion(actor, "listar_gestion") as cursor:
        cursor.execute(
            "SELECT u.id, u.usuario, u.rol_id, r.nombre, u.activo "
            "FROM usuarios u JOIN roles r ON r.id = u.rol_id ORDER BY u.usuario"
        )
        usuarios = cursor.fetchall()
        cursor.execute("SELECT id, nombre FROM roles ORDER BY nombre")
        return usuarios, cursor.fetchall()


def auditar(cursor, actor, accion, objetivo, detalle):
    cursor.execute(
        "INSERT INTO auditoria (actor_id, accion, objetivo_id, detalle) VALUES (%s, %s, %s, %s)",
        (actor, accion, objetivo, detalle),
    )


def registrar_evento(actor, accion, objetivo, detalle):
    with conectar(BASE_DATOS) as conexion, conexion.cursor() as cursor:
        auditar(cursor, actor, accion, objetivo, detalle)


def nombre_valido(nombre):
    nombre = nombre.strip()
    if not 1 <= len(nombre) <= 64:
        raise ErrorGestion("Escribe un nombre de entre 1 y 64 caracteres.")
    return nombre


def crear_usuario(actor, usuario, clave, rol):
    with gestion(actor, "crear_usuario") as cursor:
        usuario = nombre_valido(usuario)
        if not 12 <= len(clave) <= 256:
            raise ErrorGestion("La contraseña debe tener entre 12 y 256 caracteres.")
        sal = secrets.token_bytes(16)
        cursor.execute(
            "INSERT INTO usuarios (usuario, sal, clave_hash, iteraciones, rol_id) "
            "VALUES (%s, %s, %s, %s, %s)",
            (usuario, sal, derivar_clave(clave, sal, ITERACIONES), ITERACIONES, rol),
        )
        auditar(cursor, actor, "crear_usuario", cursor.lastrowid, f"Rol {rol}, activo")


def actualizar_usuario(actor, usuario_id, rol, activo):
    with gestion(actor, "actualizar_usuario", usuario_id) as cursor:
        cursor.execute("SELECT rol_id, activo FROM usuarios WHERE id = %s", (usuario_id,))
        anterior = cursor.fetchone()
        if anterior is None:
            raise ErrorGestion("No se encontró el usuario.")
        if anterior == (rol, activo):
            return
        if anterior == (ADMINISTRADOR, True) and (rol != ADMINISTRADOR or not activo):
            cursor.execute(
                "SELECT COUNT(*) FROM usuarios WHERE rol_id = %s AND activo = TRUE",
                (ADMINISTRADOR,),
            )
            if cursor.fetchone()[0] <= 1:
                raise ErrorGestion("Debe quedar al menos un administrador activo.")
        cursor.execute(
            "UPDATE usuarios SET rol_id = %s, activo = %s WHERE id = %s",
            (rol, activo, usuario_id),
        )
        detalle = f"Rol {anterior[0]} a {rol}, estado {anterior[1]} a {int(activo)}"
        auditar(cursor, actor, "actualizar_usuario", usuario_id, detalle)


def guardar_rol(actor, nombre, rol_id=None):
    with gestion(actor, "guardar_rol", rol_id) as cursor:
        nombre = nombre_valido(nombre)
        if rol_id is None:
            cursor.execute("INSERT INTO roles (nombre) VALUES (%s)", (nombre,))
            auditar(cursor, actor, "crear_rol", cursor.lastrowid, nombre)
            return
        if rol_id in (ADMINISTRADOR, OPERADOR):
            raise ErrorGestion("Este rol forma parte de la configuración inicial.")
        cursor.execute("SELECT nombre FROM roles WHERE id = %s", (rol_id,))
        anterior = cursor.fetchone()
        if anterior is None:
            raise ErrorGestion("No se encontró el rol.")
        if nombre != anterior[0]:
            cursor.execute("UPDATE roles SET nombre = %s WHERE id = %s", (nombre, rol_id))
            auditar(cursor, actor, "renombrar_rol", rol_id, f"{anterior[0]} a {nombre}")
