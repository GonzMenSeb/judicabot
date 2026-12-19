from __future__ import annotations

from pathlib import Path

from langgraph.checkpoint.sqlite import SqliteSaver


class HistorialNoReconocido(ValueError):
    def __init__(self) -> None:
        super().__init__(
            "No se pudo identificar un único historial de redacción en hilo.sqlite. "
            "No se reinició el caso; pida al administrador revisar la copia del expediente."
        )


def configuracion(lector: SqliteSaver, caso_dir: Path) -> dict:
    """Usa la identidad guardada en la base de este caso, aunque cambie el nombre de la carpeta."""
    with lector.cursor(transaction=False) as cursor:
        hilos = cursor.execute("SELECT DISTINCT thread_id FROM checkpoints LIMIT 2").fetchall()
        if not hilos:
            return {"configurable": {"thread_id": caso_dir.name}}
        if len(hilos) != 1:
            raise HistorialNoReconocido()
        (identificador,) = hilos[0]
        raiz = cursor.execute(
            "SELECT 1 FROM checkpoints WHERE thread_id = ? AND checkpoint_ns = '' LIMIT 1", (identificador,)
        ).fetchone()
        if raiz is None:
            raise HistorialNoReconocido()
        return {"configurable": {"thread_id": identificador}}
