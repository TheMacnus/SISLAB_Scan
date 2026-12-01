from getpass import getpass
import sys

import pymysql

import base_datos as db


def principal():
    if not sys.stdin.isatty():
        print("Ejecuta esta operación en la consola interactiva del servidor.")
        return 1
    try:
        if db.inicializar():
            print("La base ya tiene una cuenta. Gestiona los usuarios desde la aplicación local.")
            return 1
        usuario = input("Usuario administrador: ").strip()
        if not 1 <= len(usuario) <= 64:
            print("El usuario debe tener entre 1 y 64 caracteres.")
            return 1
        clave = getpass("Contraseña: ")
        if not 12 <= len(clave) <= 256 or clave != getpass("Confirmar contraseña: "):
            print("Las contraseñas deben coincidir y tener entre 12 y 256 caracteres.")
            return 1
        if not db.crear_primera_cuenta(usuario, clave):
            print("La base ya tiene una cuenta.")
            return 1
        print("Administrador inicial creado.")
        return 0
    except (pymysql.MySQLError, ValueError, RuntimeError, OSError) as error:
        db.registrar_incidente("crear_cuenta_inicial", None, None, error)
        print("No se pudo completar el alta inicial. Revisa XAMPP e incidentes.log.")
        return 1


if __name__ == "__main__":
    sys.exit(principal())
