from collections import Counter
from statistics import median


def filtrar(diagnosticos, activo=None, estado=None, desde=None, hasta=None):
    return [
        fila for fila in diagnosticos
        if (not activo or fila[3] == activo)
        and (not estado or fila[5] == estado)
        and (not desde or fila[4].date() >= desde)
        and (not hasta or fila[4].date() <= hasta)
    ]


def porcentaje(numerador, denominador):
    return round(100 * numerador / denominador, 1) if denominador else None


def calcular(filas, inventario):
    vigentes = {fila[0] for fila in inventario if fila[5]}
    activos = {fila[3] for fila in filas if fila[3]} & vigentes
    abiertos = [fila[6] for fila in filas if fila[5].removeprefix("Prueba · ") == "Completado"]
    estados = Counter(fila[5] for fila in filas)
    return {
        "diagnosticos": len(filas),
        "cobertura": porcentaje(len(activos), len(vigentes)),
        "activos": len(activos),
        "vigentes": len(vigentes),
        "completados": len(abiertos),
        "porcentaje_completados": porcentaje(len(abiertos), len(filas)),
        "puertos": sum(abiertos),
        "puertos_confirmados": sum(fila[6] for fila in filas),
        "promedio": round(sum(abiertos) / len(abiertos), 2) if abiertos else None,
        "mediana": median(abiertos) if abiertos else None,
        "estados": [(estado, n, porcentaje(n, len(filas))) for estado, n in estados.most_common()],
    }
