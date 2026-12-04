"""Deltas de permisos de documentos: un permiso nuevo para la jefa de SE y `admin`.

- `init-reemplazo-docs` (2026-10-15) corre SOLO
  `reemplazo_2026_10/27_insert_doc_replacement_perm.sql`.
- `init-subida-por-jefa` (2026-12-03) corre SOLO
  `subida_jefa_2026_12/29_insert_doc_upload_on_behalf_perm.sql`.

Vive en su propio módulo porque `deltas.py` ya roza el tope de 800 líneas.
"""
import click

from itcj2.cli.titulatec._common import (
    DML_TITULATEC,
    _abortar_con,
    titulatec_cli,
)

# Cada SQL inserta su permiso y lo concede EXPLICITO a `titulatec_school_services_head`
# Y a `admin`. En produccion el 15 NUNCA se re-corre (reparte todo titulatec a
# `admin`), asi que cada comando corre SOLO su archivo. Invalida el cache de authz
# SOLO de titulatec (nunca `invalidate_all`).
_DOC_PERM_ROLES = ("titulatec_school_services_head", "admin")

_DML_REEMPLAZO_2026_10_DIR = "reemplazo_2026_10"
_DML_REEMPLAZO_2026_10_FILES = ["27_insert_doc_replacement_perm.sql"]
_REPLACEMENT_PERM = "titulatec.document.api.request_replacement"

_DML_SUBIDA_JEFA_2026_12_DIR = "subida_jefa_2026_12"
_DML_SUBIDA_JEFA_2026_12_FILES = ["29_insert_doc_upload_on_behalf_perm.sql"]
_UPLOAD_ON_BEHALF_PERM = "titulatec.document.api.upload.on_behalf"


def _verify_doc_perm(code: str) -> list[str]:
    """Comprueba que el SQL ATERRIZO: el permiso `code` existe y lo tienen los
    `_DOC_PERM_ROLES`. Devuelve problemas (contrato de `_verify_reportes`).
    Sesion propia, solo lectura."""
    from sqlalchemy import text

    from itcj2.database import SessionLocal

    problemas: list[str] = []
    db = SessionLocal()
    try:
        existe = db.execute(
            text("SELECT 1 FROM core_permissions p JOIN core_apps a ON a.id = p.app_id "
                 "WHERE a.key = 'titulatec' AND p.code = :code"),
            {"code": code},
        ).first()
        if existe is None:
            return [f"permiso ausente: {code}"]
        for rol in _DOC_PERM_ROLES:
            concedido = db.execute(
                text("SELECT 1 FROM core_role_permissions rp "
                     "JOIN core_roles r ON r.id = rp.role_id "
                     "JOIN core_permissions p ON p.id = rp.perm_id "
                     "JOIN core_apps a ON a.id = p.app_id "
                     "WHERE a.key = 'titulatec' AND r.name = :rol AND p.code = :code"),
                {"rol": rol, "code": code},
            ).first()
            if concedido is None:
                problemas.append(f"el rol {rol} no tiene {code}")
    finally:
        db.close()
    return problemas


def _run_doc_perm_delta(carpeta: str, archivos: list[str], code: str, verify,
                        dry_run: bool) -> None:
    """Corre SOLO `carpeta/archivos`, invalida el cache de authz de titulatec y
    verifica con `verify()` (aborta si algo no aterrizo). `dry_run`: comprueba
    que los archivos existen y los lista, sin escribir."""
    archivos = [f"{carpeta}/{n}" for n in archivos]
    faltan = [n for n in archivos if not (DML_TITULATEC / n).exists()]

    if dry_run:
        if faltan:
            click.echo(click.style(f"ERROR: faltan archivos en disco: {faltan}", fg="red"))
        else:
            click.echo("Archivos en disco: OK. Se ejecutarian:")
            for nombre in archivos:
                click.echo(f"  {nombre}")
        click.echo("Dry-run: no se ejecuto nada.")
        if faltan:
            raise click.Abort()
        return

    if faltan:
        _abortar_con([f"faltan archivos en disco: {faltan} "
                      "(database/ esta gitignored: subelos al host)"])

    from itcj2.cli.core import execute_sql_file

    for nombre in archivos:
        click.echo(f"   Ejecutando: {nombre}")
        execute_sql_file(str(DML_TITULATEC / nombre), invalidate_authz=False)
        click.echo(f"   Completado: {nombre}")

    # Tras el commit y ANTES de verificar; best-effort (Redis caido = TTL de 5 min).
    from itcj2.core.services.authz_cache import invalidate_app
    invalidate_app("titulatec")
    click.echo("Cache de authz de titulatec invalidado (solo esta app).")

    problemas = verify()
    if problemas:
        _abortar_con(problemas)

    click.echo(click.style(
        f"OK: {code} existe y lo tienen {' y '.join(_DOC_PERM_ROLES)}.", fg="green"))


def _verify_reemplazo_docs() -> list[str]:
    """`_verify_doc_perm` del permiso de pedir reemplazo."""
    return _verify_doc_perm(_REPLACEMENT_PERM)


def _verify_subida_jefa() -> list[str]:
    """`_verify_doc_perm` del permiso de subir por el egresado."""
    return _verify_doc_perm(_UPLOAD_ON_BEHALF_PERM)


@titulatec_cli.command("init-reemplazo-docs")
@click.option("--dry-run", is_flag=True,
              help="Comprueba los archivos en disco y los lista, sin escribir nada.")
def init_reemplazo_docs_command(dry_run):
    """Da de alta el permiso de pedir reemplazo de documentos en cotejo.

    Corre `reemplazo_2026_10/27_insert_doc_replacement_perm.sql` (inserta
    `titulatec.document.api.request_replacement` y lo concede a
    `titulatec_school_services_head` y a `admin`). Corre SOLO ese archivo: NO
    re-ejecuta el 15 ni el resto de `SEED_FILES`. Idempotente (ON CONFLICT).
    Invalida el cache de authz solo de titulatec y VERIFICA con
    `_verify_reemplazo_docs()`; aborta si algo no aterrizo. `--dry-run`:
    comprueba que los archivos existen y los lista, sin escribir.
    """
    _run_doc_perm_delta(_DML_REEMPLAZO_2026_10_DIR, _DML_REEMPLAZO_2026_10_FILES,
                        _REPLACEMENT_PERM, _verify_reemplazo_docs, dry_run)


@titulatec_cli.command("init-subida-por-jefa")
@click.option("--dry-run", is_flag=True,
              help="Comprueba los archivos en disco y los lista, sin escribir nada.")
def init_subida_por_jefa_command(dry_run):
    """Da de alta el permiso de subir documentos de la fase 1 por el egresado.

    Corre `subida_jefa_2026_12/29_insert_doc_upload_on_behalf_perm.sql`
    (inserta `titulatec.document.api.upload.on_behalf` y lo concede a
    `titulatec_school_services_head` y a `admin`). Corre SOLO ese archivo: NO
    re-ejecuta el 15 ni el resto de `SEED_FILES`. Idempotente (ON CONFLICT).
    Invalida el cache de authz solo de titulatec y VERIFICA con
    `_verify_subida_jefa()`; aborta si algo no aterrizo. `--dry-run`:
    comprueba que los archivos existen y los lista, sin escribir.
    """
    _run_doc_perm_delta(_DML_SUBIDA_JEFA_2026_12_DIR, _DML_SUBIDA_JEFA_2026_12_FILES,
                        _UPLOAD_ON_BEHALF_PERM, _verify_subida_jefa, dry_run)
