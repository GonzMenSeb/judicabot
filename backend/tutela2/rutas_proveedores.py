from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from tutela2 import preferencias as pref
from tutela2 import proveedores

router = APIRouter(tags=["ia"])

Tipo = Literal["anthropic", "gemini", "jev"]
EstadoClave = Literal["lista", "sin_clave", "invalida", "ilegible", "rechazada"]


class ProveedorVista(BaseModel):
    id: str = Field(description="`admin-anthropic`, `admin-gemini` o `admin-jev` para los de la administración; `propio-…` para los del usuario.")
    tipo: Tipo
    nombre: str
    origen: Literal["administracion", "propio"]
    modelo: str | None = Field(description="El modelo que fija este proveedor propio; `null` usa el de las preferencias (y siempre en los de la administración).")
    estado: EstadoClave = Field(
        description="`lista` es que la clave está presente y bien formada: no se prueba con el proveedor hasta usarla. Nunca se devuelve la clave."
    )
    mensaje: str | None = Field(description="Qué pasa y quién debe corregirlo cuando el estado no es `lista`.")
    predeterminado: bool = Field(description="El proveedor que dejó la administración: no se puede quitar y es el que rige cuando el usuario no eligió otro.")
    activo: bool
    eliminable: bool


class GrupoProveedores(BaseModel):
    activo: str
    predeterminado: str
    proveedores: list[ProveedorVista]


class AjusteGuardado(BaseModel):
    campo: str
    etiqueta: str
    guardado: str
    administracion: str = Field(description="Lo que fija la administración para ese ajuste.")
    variable: str
    rige: bool = Field(description="`true` si el usuario lo fijó a propósito y manda sobre la administración; `false` si es de antes y se usa el de la administración.")


class ProveedoresEstado(BaseModel):
    propios_permitidos: bool = Field(description="`false` si la administración no deja agregar proveedores propios en este servidor.")
    max_propios: int
    propios_persisten: bool = Field(description="Siempre `false`: las claves propias viven solo en la memoria del servidor y se pierden al reiniciarlo.")
    redaccion: GrupoProveedores
    jev: GrupoProveedores
    ajustes_guardados: list[AjusteGuardado]


class ProveedorNuevo(BaseModel):
    tipo: Tipo
    clave: str
    nombre: str | None = None
    modelo: str | None = None


def _vista_admin(tipo: str, predeterminado: bool, activo: bool) -> ProveedorVista:
    estado, _ = proveedores.estado_admin(tipo)
    return ProveedorVista(
        id=proveedores.id_admin(tipo),
        tipo=tipo,  # type: ignore[arg-type]
        nombre=proveedores.NOMBRES[tipo],
        origen="administracion",
        modelo=None,
        estado=estado,
        mensaje=proveedores.describir(estado, tipo, "administracion"),
        predeterminado=predeterminado,
        activo=activo,
        eliminable=False,
    )


def _vista_propio(p: proveedores.Propio, activo: bool) -> ProveedorVista:
    return ProveedorVista(
        id=p.id,
        tipo=p.tipo,  # type: ignore[arg-type]
        nombre=p.nombre,
        origen="propio",
        modelo=p.modelo,
        estado=p.estado,
        mensaje=proveedores.describir(p.estado, p.tipo, "propio"),
        predeterminado=False,
        activo=activo,
        eliminable=True,
    )


def _grupo_redaccion() -> GrupoProveedores:
    from tutela2 import server

    propio = proveedores.activo("redaccion")
    tipo_activo = pref.proveedor_activo(server.preferencias_efectivas())
    defecto = pref.proveedor_de_la_administracion()
    tipos = [defecto] + [
        t for t in proveedores.TIPOS_REDACCION if t != defecto and (proveedores.estado_admin(t)[0] != "sin_clave" or (propio is None and t == tipo_activo))
    ]
    activo = propio.id if propio is not None else proveedores.id_admin(tipo_activo)
    lista = [_vista_admin(t, t == defecto, proveedores.id_admin(t) == activo) for t in tipos]
    lista += [_vista_propio(p, p.id == activo) for p in proveedores.propios("redaccion")]
    return GrupoProveedores(activo=activo, predeterminado=proveedores.id_admin(defecto), proveedores=lista)


def _grupo_jev() -> GrupoProveedores:
    propio = proveedores.activo("jev")
    activo = propio.id if propio is not None else proveedores.id_admin("jev")
    lista = [_vista_admin("jev", True, propio is None)]
    lista += [_vista_propio(p, p.id == activo) for p in proveedores.propios("jev")]
    return GrupoProveedores(activo=activo, predeterminado=proveedores.id_admin("jev"), proveedores=lista)


def _estado() -> ProveedoresEstado:
    from tutela2 import server

    return ProveedoresEstado(
        propios_permitidos=proveedores.propios_permitidos(),
        max_propios=proveedores.MAX_PROPIOS,
        propios_persisten=False,
        redaccion=_grupo_redaccion(),
        jev=_grupo_jev(),
        ajustes_guardados=[AjusteGuardado(**a.__dict__) for a in pref.ajustes_guardados(server._preferencias())],
    )


def _fallar(e: proveedores.ErrorProveedor) -> HTTPException:
    return HTTPException(e.estado, str(e))


@router.get("/api/ia/proveedores", response_model=ProveedoresEstado)
def listar_proveedores() -> ProveedoresEstado:
    return _estado()


@router.post("/api/ia/proveedores", response_model=ProveedoresEstado, status_code=201)
def agregar_proveedor(body: ProveedorNuevo) -> ProveedoresEstado:
    try:
        proveedores.agregar(body.tipo, body.clave, body.nombre, body.modelo)
    except proveedores.ErrorProveedor as e:
        raise _fallar(e) from e
    return _estado()


@router.put("/api/ia/proveedores/{id}/activo", response_model=ProveedoresEstado)
def elegir_proveedor(id: str) -> ProveedoresEstado:
    from tutela2 import server

    estado = _estado()
    por_id = {p.id: p for grupo in (estado.redaccion, estado.jev) for p in grupo.proveedores}
    if id not in por_id:
        raise HTTPException(404, "Ese proveedor no existe.")
    elegido = por_id[id]
    try:
        if elegido.origen == "propio":
            proveedores.elegir_propio(id)
        else:
            proveedores.elegir_administracion(proveedores.grupo_de(elegido.tipo))
            if elegido.tipo != "jev":
                archivo = server._preferencias()
                if elegido.tipo == pref.proveedor_de_la_administracion():
                    pref.quitar_campos(archivo, ["proveedor"])
                else:
                    pref.actualizar(archivo, pref.Preferencias(proveedor=elegido.tipo))
    except proveedores.ErrorProveedor as e:
        raise _fallar(e) from e
    return _estado()


@router.delete("/api/ia/proveedores/{id}", response_model=ProveedoresEstado)
def quitar_proveedor(id: str) -> ProveedoresEstado:
    try:
        proveedores.quitar(id)
    except proveedores.ErrorProveedor as e:
        raise _fallar(e) from e
    return _estado()


@router.post("/api/ia/restablecer", response_model=ProveedoresEstado)
def restablecer_ajustes() -> ProveedoresEstado:
    from tutela2 import server

    pref.restablecer(server._preferencias())
    return _estado()
