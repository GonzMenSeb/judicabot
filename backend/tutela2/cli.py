from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from pathlib import Path

from tutela2 import api, jev_bench
from tutela2.config import Config
from tutela2.jev import HttpJev

COMANDOS = (
    "config-default",
    "prompts-default",
    "nuevo",
    "revisar",
    "iniciar",
    "estado",
    "decidir",
    "continuar",
    "jev-bench",
    "proveedores",
)
RAIZ_REPO = Path(__file__).resolve().parents[2]


def _tipo_json(valor: object) -> str:
    if valor is None:
        return "null"
    if isinstance(valor, list):
        return "una lista"
    if isinstance(valor, str):
        return "un texto"
    if isinstance(valor, bool):
        return "un valor Sí/No"
    return "un número"


def _json(parser: argparse.ArgumentParser, ruta: Path | None, opcion: str) -> dict | None:
    """Lee el objeto JSON de ``opcion``; con un archivo ausente, ilegible, vacío o que no es un objeto termina con exit 2."""
    if ruta is None:
        return None
    try:
        texto = ruta.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError:
        parser.error(f"{opcion}: {ruta} no está en UTF-8; guárdelo como UTF-8 (en el Bloc de notas: Guardar como > Codificación UTF-8).")
    except FileNotFoundError:
        parser.error(f"{opcion}: no existe el archivo {ruta}.")
    except OSError as e:
        parser.error(f"{opcion}: no se pudo leer {ruta} ({e.strerror or e}).")
    if not texto.strip():
        parser.error(f"{opcion}: {ruta} está vacío; debe contener un objeto JSON con sus campos.")
    try:
        valor = json.loads(texto)
    except json.JSONDecodeError as e:
        parser.error(f"{opcion}: {ruta} no es JSON válido (línea {e.lineno}, columna {e.colno}).")
    if not isinstance(valor, dict):
        parser.error(f"{opcion}: {ruta} debe contener un objeto JSON ({{...}}), no {_tipo_json(valor)}.")
    if not valor:
        parser.error(f"{opcion}: {ruta} contiene un objeto vacío; indique al menos un campo.")
    return valor


def _caso_valido(parser: argparse.ArgumentParser, comando: str, caso: Path) -> None:
    try:
        if not caso.exists():
            parser.error(f"No existe la carpeta del caso: {caso}.")
        if not caso.is_dir():
            parser.error(f"--caso debe ser la carpeta del caso, no un archivo: {caso}.")
        if comando == "nuevo" and not (caso / "insumos").is_dir():
            parser.error(
                f"La carpeta del caso no tiene insumos: no existe {caso / 'insumos'}. --caso es la carpeta del caso, y "
                "el expediente va dentro de insumos/ (por ejemplo insumos/01PrimeraInstancia)."
            )
        if comando == "nuevo" and not any(f.is_file() for f in (caso / "insumos").rglob("*")):
            print(f"Aviso: {caso / 'insumos'} está vacía; el caso quedará incompleto.", file=sys.stderr)
    except OSError as e:
        parser.error(f"No se puede acceder a la carpeta del caso {caso}: {e.strerror or e}.")


def _jev_bench(parser: argparse.ArgumentParser, args: argparse.Namespace) -> int:
    if args.referencia is None:
        parser.error("--referencia es obligatorio para jev-bench")
    if not (args.referencia / "analisis" / "ground_truth_1a.json").is_file():
        parser.error(f"No existe {args.referencia / 'analisis' / 'ground_truth_1a.json'}")
    salida = args.salida.resolve() if args.salida else None
    if salida is not None and (RAIZ_REPO / ".git").exists() and salida.is_relative_to(RAIZ_REPO):
        parser.error("--salida no puede estar dentro del repositorio: el informe contiene datos de los casos")
    clave = os.environ.get("JEV_API_KEY", "").strip()
    if not clave:
        parser.error("Falta la variable de entorno JEV_API_KEY (uv run --env-file ../.local.env tutela2 jev-bench ...)")
    cfg = Config()
    informe = jev_bench.correr(args.referencia, HttpJev(clave, cfg.jev.timeout_s), cfg, args.invertir)
    texto = jev_bench.informe_markdown(informe)
    if salida is None:
        print(texto, end="")
    else:
        salida.parent.mkdir(parents=True, exist_ok=True)
        salida.write_text(texto, encoding="utf-8")
        print(f"Informe escrito en {salida}", file=sys.stderr)
    return 0


ESTADOS_ADMIN = {
    "lista": "lista",
    "sin_clave": "sin clave (no está configurada)",
    "invalida": "no es válida",
    "ilegible": "el archivo no se puede leer",
    "rechazada": "rechazada por el proveedor",
}


def _proveedores(args: argparse.Namespace) -> int:
    """Estado de lo que provee la administración, sin claves ni llamadas de red: sale con 0 solo si el proveedor predeterminado está listo."""
    from tutela2 import proveedores

    try:
        archivo = Path(os.environ.get("CASOS_DIR") or RAIZ_REPO / "casos").expanduser() / ".preferencias.json"
        resumen = proveedores.resumen_admin(archivo)
    except Exception as e:
        print(f"tutela2 proveedores: no se pudo leer la configuración ({type(e).__name__}).", file=sys.stderr)
        return 2
    predeterminado = next(p for p in resumen["redaccion"]["proveedores"] if p["predeterminado"])
    if args.json:
        print(json.dumps(resumen, ensure_ascii=False, indent=2))
    else:
        for grupo, titulo in (("redaccion", "Redacción"), ("jev", "Jev")):
            for p in resumen[grupo]["proveedores"]:
                origen = ""
                if p["origen"] == "archivo":
                    origen = ", el archivo indicado no existe" if p["estado"] == "sin_clave" else ", desde un archivo"
                elif p["origen"] == "env":
                    origen = ", desde una variable de entorno"
                marca = " (predeterminado)" if p["predeterminado"] and grupo == "redaccion" else ""
                print(f"{titulo}: {proveedores.NOMBRES[p['tipo']]}{marca}: {ESTADOS_ADMIN[p['estado']]}{origen}.")
        print(f"Proveedores propios de los usuarios: {'permitidos' if resumen['propios_permitidos'] else 'bloqueados'}.")
        for a in resumen["ajustes_guardados"]:
            print(f"Ajuste guardado «{a['campo']}»: {'rige sobre la administración' if a['rige'] else 'no rige, se usa el de la administración'}.")
    return 0 if predeterminado["estado"] == "lista" else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="tutela2", description="Proyecto de fallos de tutela de segunda instancia")
    parser.add_argument("comando", choices=COMANDOS)
    parser.add_argument("--caso", type=Path, help="Carpeta del caso")
    parser.add_argument("--json", action="store_true", help="Solo para proveedores: el estado como un objeto JSON (versión 1)")
    parser.add_argument("--decision", type=Path, help="Archivo JSON con la decisión (solo para decidir)")
    parser.add_argument("--roles", type=Path, help="JSON {doc_id: rol} (solo para revisar)")
    parser.add_argument("--auto", type=Path, help="JSON con los datos del auto (solo para revisar)")
    parser.add_argument("--referencia", type=Path, help="Carpeta referencia/ (solo para jev-bench)")
    parser.add_argument("--invertir", action="store_true", help="Repite con las opciones en orden inverso (solo para jev-bench)")
    parser.add_argument("--salida", type=Path, help="Archivo del informe, fuera del repositorio (solo para jev-bench)")
    parser.add_argument(
        "--forzar",
        action="store_true",
        help="Solo para continuar: reintenta aunque la IA haya fallado varias veces seguidas (puede volver a cobrar el expediente)",
    )
    parser.add_argument(
        "--confirmar-sin-texto",
        nargs="+",
        metavar="ID",
        help="Solo para iniciar: acepta redactar sin el texto de las piezas obligatorias indicadas por su doc_id",
    )
    parser.add_argument(
        "--descartar",
        action="store_true",
        help=(
            "Con nuevo o iniciar: confirma que se descarten el borrador, la decisión y el fallo ya generados "
            "(antes se guarda una copia del caso en la papelera)"
        ),
    )
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="%(asctime)s %(name)s %(levelname)s %(message)s")

    if args.comando == "jev-bench":
        return _jev_bench(parser, args)
    if args.comando == "proveedores":
        return _proveedores(args)

    if args.comando == "config-default":
        resultado = api.config_default()
    elif args.comando == "prompts-default":
        resultado = api.prompts_default()
    else:
        if args.caso is None:
            parser.error("--caso es obligatorio para este comando")
        _caso_valido(parser, args.comando, args.caso)
        if args.comando == "decidir":
            if args.decision is None:
                parser.error("--decision es obligatorio para decidir")
            resultado = api.decidir(args.caso, _json(parser, args.decision, "--decision"))
            if resultado.get("decision_rechazada"):
                motivos = " ".join(dict.fromkeys((resultado.get("payload") or {}).get("errores") or []))
                resultado = {**resultado, "ok": False, "error": f"Su decisión no se aplicó: {motivos}"}
                print(resultado["error"], file=sys.stderr)
        elif args.comando == "revisar":
            roles = _json(parser, args.roles, "--roles")
            if roles is not None and not all(isinstance(rol, str) for rol in roles.values()):
                parser.error("--roles: cada documento debe llevar su rol como texto, por ejemplo {\"1a-001\": \"fallo_a_quo\"}.")
            resultado = api.revisar(args.caso, roles, _json(parser, args.auto, "--auto"))
        elif args.comando == "continuar":
            resultado = api.continuar(args.caso, forzar=args.forzar)
        elif args.comando == "iniciar":
            resultado = api.iniciar(args.caso, descartar=args.descartar, confirmar_sin_texto=args.confirmar_sin_texto)
            if not resultado["ok"] and (ids := resultado["resumen"].get("obligatorios_sin_texto")):
                resultado["error"] += f" Para continuar, use --confirmar-sin-texto {' '.join(ids)}."
        elif args.comando == "nuevo":
            resultado = api.nuevo(args.caso, descartar=args.descartar)
        else:
            resultado = getattr(api, args.comando)(args.caso)

    print(json.dumps(resultado, ensure_ascii=False, indent=2))
    return 0 if resultado.get("ok", True) else 1


if __name__ == "__main__":
    sys.exit(main())
