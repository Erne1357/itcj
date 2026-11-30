"""Cierre 2026-11-30: con la convocatoria cerrada nadie libera ni cobra el no
adeudo de biblioteca.

Biblioteca, Caja, el cotejo y el expediente pasan por el MISMO service
(`LibraryClearanceService`), así que el candado vive ahí
(`_assert_cohort_open`, el predicado global `student_writes_open`). Las
reversas siguen (corrigen, no liberan) y la previa IMPORTADA también (registra
un papel ya pagado dentro de la inscripción). `cerrar_convocatorias` cierra
TODAS después de armar la escena: `make_process` abre la suya. Donación $0
para que «Sin adeudo» libere directo (total 0, D18).
"""
from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch
from urllib.parse import unquote

import pytest

import itcj2.models  # noqa: F401
from itcj2.apps.titulatec.services.library_clearance_service import (
    MSG_CONVOCATORIA_CERRADA, LibraryClearanceService,
)
from itcj2.core.utils.timezone import db_now
from tests.fastapi.titulatec.test_cashier_inbox import URL as CAJA, make_cashier_staff  # noqa: F401
from tests.fastapi.titulatec.test_library_inbox import URL as BIBLIOTECA, make_library_staff  # noqa: F401
from tests.fastapi.titulatec.test_library_clearance_service import (  # noqa: F401
    NOTIFY, _a_caja, _pagar, actores, nuevo,
)


SIN_DONACION = Decimal("0.00")


def _previa(db, esc, actor, by):
    with patch(NOTIFY):
        return LibraryClearanceService.register_prior(
            db, esc.clearance.id, actor.id if actor else None,
            issued_on=db_now().date() - timedelta(days=5), by=by,
            commit=by != "import")


def _observar(db, esc, actor):
    with patch(NOTIFY):
        LibraryClearanceService.observe(db, esc.clearance.id, reason="Falta un libro",
                                        actor_id=actor.id)


# Cada acción que libera (o manda a Caja): (estado de partida, cómo llegar, la acción).
_ACCIONES = {
    "sin_adeudo": ("pending", None,
                   lambda db, esc, a: _a_caja(db, esc, a.biblioteca, debt=Decimal("0"))),
    "con_adeudo": ("pending", None,
                   lambda db, esc, a: _a_caja(db, esc, a.biblioteca)),
    "corregir": ("awaiting_payment", lambda db, esc, a: _a_caja(db, esc, a.biblioteca),
                 lambda db, esc, a: _a_caja(db, esc, a.biblioteca2, debt=Decimal("50"))),
    "pago_caja": ("awaiting_payment", lambda db, esc, a: _a_caja(db, esc, a.biblioteca),
                  lambda db, esc, a: _pagar(db, esc, a.caja)),
    "previa_biblioteca": ("pending", None,
                          lambda db, esc, a: _previa(db, esc, a.biblioteca, "library")),
    "previa_escolares": ("pending", None,
                         lambda db, esc, a: _previa(db, esc, a.se, "school_services")),
    "observar": ("pending", None, lambda db, esc, a: _observar(db, esc, a.biblioteca)),
    "activar": ("observed", lambda db, esc, a: _observar(db, esc, a.biblioteca),
                lambda db, esc, a: LibraryClearanceService.reenable(
                    db, esc.clearance.id, actor_id=a.biblioteca.id)),
}


@pytest.mark.parametrize("accion", sorted(_ACCIONES))
def test_convocatoria_cerrada_nadie_libera_ni_cobra(db_session, nuevo, actores,
                                                    cerrar_convocatorias, accion):
    estado, preparar, hacer = _ACCIONES[accion]
    esc = nuevo(donation=SIN_DONACION)
    if preparar:
        preparar(db_session, esc, actores)
    db_session.refresh(esc.clearance)
    assert esc.clearance.status == estado
    cerrar_convocatorias()

    with pytest.raises(ValueError, match="La convocatoria ya finalizó"):
        hacer(db_session, esc, actores)

    db_session.refresh(esc.clearance)
    assert esc.clearance.status == estado


@pytest.mark.parametrize("accion", ["sin_adeudo", "pago_caja", "previa_biblioteca"])
def test_con_la_convocatoria_abierta_la_misma_accion_si_pasa(db_session, nuevo, actores,
                                                             accion):
    """Discriminador: el candado es la ventana, no la escena."""
    estado, preparar, hacer = _ACCIONES[accion]
    esc = nuevo(donation=SIN_DONACION)
    if preparar:
        preparar(db_session, esc, actores)

    hacer(db_session, esc, actores)

    db_session.refresh(esc.clearance)
    assert esc.clearance.status == "cleared"


def test_las_reversas_siguen_con_la_convocatoria_cerrada(db_session, nuevo, actores,
                                                         cerrar_convocatorias):
    pagado, sin_cargo = nuevo(donation=SIN_DONACION), nuevo(donation=SIN_DONACION)
    _a_caja(db_session, pagado, actores.biblioteca)
    _pagar(db_session, pagado, actores.caja)
    _a_caja(db_session, sin_cargo, actores.biblioteca, debt=Decimal("0"))
    for esc in (pagado, sin_cargo):
        db_session.refresh(esc.clearance)
        assert esc.clearance.status == "cleared"
    cerrar_convocatorias()

    with patch(NOTIFY):
        LibraryClearanceService.revert_payment(db_session, pagado.clearance.id,
                                               actores.caja.id, "Cobro equivocado")
        LibraryClearanceService.revert_clearance(db_session, sin_cargo.clearance.id,
                                                 actores.biblioteca.id, "Sí debía")

    db_session.refresh(pagado.clearance)
    db_session.refresh(sin_cargo.clearance)
    assert pagado.clearance.status == "awaiting_payment"
    assert sin_cargo.clearance.status == "pending"


def test_la_previa_importada_sigue_con_la_convocatoria_cerrada(db_session, nuevo,
                                                                cerrar_convocatorias):
    esc = nuevo()
    cerrar_convocatorias()

    _previa(db_session, esc, None, "import")

    db_session.refresh(esc.clearance)
    assert (esc.clearance.status, esc.clearance.cleared_via) == ("cleared", "prior")


def test_el_lote_omite_cada_fila_con_el_motivo(db_session, nuevo, actores,
                                               cerrar_convocatorias):
    esc = nuevo()
    cerrar_convocatorias()

    with patch(NOTIFY):
        out = LibraryClearanceService.register_no_debt_bulk(
            db_session, [esc.clearance.id, 987654321], actores.biblioteca.id)

    assert out["done"] == 0
    assert out["skipped"][0] == (esc.clearance.id, MSG_CONVOCATORIA_CERRADA)
    assert out["skipped"][1][1].startswith("No existe")
    db_session.refresh(esc.clearance)
    assert esc.clearance.status == "pending"


def test_caja_registrar_pago_responde_400_con_el_motivo(client_as, db_session, nuevo, actores,
                                                         make_cashier_staff,
                                                         cerrar_convocatorias):
    staff = make_cashier_staff()
    esc = nuevo()
    _a_caja(db_session, esc, actores.biblioteca)
    db_session.refresh(esc.clearance)
    total = str(esc.clearance.total_amount)
    cerrar_convocatorias()

    resp = client_as(staff).post(
        f"{CAJA}/{esc.clearance.id}/pagar",
        data={"tab": "por_cobrar", "q": "", "dia": "", "page": "1",
              "expected_status": "awaiting_payment", "expected_total": total})

    assert resp.status_code == 400
    assert unquote(resp.headers["X-Tt-Error"]) == MSG_CONVOCATORIA_CERRADA
    db_session.refresh(esc.clearance)
    assert esc.clearance.status == "awaiting_payment"


def test_caja_cerrada_no_ofrece_registrar_pago(client_as, db_session, nuevo, actores,
                                               make_cashier_staff, cerrar_convocatorias):
    staff = make_cashier_staff()
    esc = nuevo(control_number="99700871", donation=SIN_DONACION)
    _a_caja(db_session, esc, actores.biblioteca)

    abierta = client_as(staff).get(f"{CAJA}/body?q=99700871").text
    cerrar_convocatorias()
    cerrada = client_as(staff).get(f"{CAJA}/body?q=99700871").text

    assert f"/caja/{esc.clearance.id}/pagar" in abierta
    assert 'id="tt-cashier-cohort-closed"' not in abierta
    assert f"/caja/{esc.clearance.id}/pagar" not in cerrada
    assert 'id="tt-cashier-cohort-closed"' in cerrada


def test_biblioteca_cerrada_solo_ofrece_reversas(client_as, db_session, nuevo, actores,
                                                  make_library_staff, cerrar_convocatorias):
    """«Por revisar» sin «Sin adeudo» (fila ni lote) ni «Dictaminar…»;
    «Liberados» conserva «Revertir…»."""
    staff = make_library_staff()
    pendiente = nuevo(donation=SIN_DONACION)
    liberado = nuevo(donation=SIN_DONACION)
    _a_caja(db_session, liberado, actores.biblioteca, debt=Decimal("0"))
    c = client_as(staff)

    abierta = c.get(f"{BIBLIOTECA}/body?status=pending").text
    cerrar_convocatorias()
    cerrada = c.get(f"{BIBLIOTECA}/body?status=pending").text
    liberados = c.get(f"{BIBLIOTECA}/body?status=cleared").text

    registrar = f"/biblioteca/{pendiente.clearance.id}/registrar"
    assert registrar in abierta and "tt-lib-bulk-btn" in abierta
    assert registrar not in cerrada and "tt-lib-bulk-btn" not in cerrada
    assert 'id="tt-lib-cohort-closed"' in cerrada
    assert f"/biblioteca/{liberado.clearance.id}/revertir" in liberados
