from __future__ import annotations

import csv
import io

COLUMNAS = [
    "proceso", "expediente_tipo", "expediente_numero", "magistrado_a", "sala",
    "sentencia_tipo", "sentencia", "fecha_sentencia", "sv_spv", "av_apv",
]
FILAS = [
    ("T-200/22", "José Fernando Reyes Cuartas", "2022-06-06"),
    ("SU-082/95", "Jorge Arango Mejía", "1995-03-01"),
]


def csv_bytes() -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf, quoting=csv.QUOTE_ALL)
    w.writerow(COLUMNAS)
    for clave, mp, fecha in FILAS:
        w.writerow(["Tutela", clave.split("-")[0], "1", mp, "Sala de prueba", clave.split("-")[0], clave, fecha + "T00:00:00.000", "s.d.", "s.d."])
    return buf.getvalue().encode("utf-8")
