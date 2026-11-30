"""Cierre de convocatoria: el egresado queda en SOLO CONSULTA (2026-11-29).

Pasado el `closes_at` (y mientras ninguna otra convocatoria esté en su
ventana) el alumno ve todo pero no cambia nada: ningún método que no sea de
lectura pasa por el router de `pages/student.py`. El personal no pasa por ese
router y sigue con todo.

`student_writes_open` es GLOBAL: en la base de dev vive la convocatoria real,
así que cada prueba del candado cierra TODAS con `cerrar_convocatorias`.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta
from urllib.parse import unquote

from fastapi.routing import APIRoute

from itcj2.apps.titulatec.services.cohort_service import CohortService
from itcj2.core.utils.timezone import db_now
from tests.fastapi.titulatec.test_self_booking_routes import AGENDAR, CITA, escena  # noqa: F401
from tests.fastapi.titulatec.test_student_documents_status import PDF, esc  # noqa: F401

MSG = CohortService.STUDENT_CLOSED_MSG
DOCS = "/titulatec/student/documents"


def _msg(resp) -> str:
    return unquote(resp.headers.get("X-Tt-Error", ""))


# =========================================================================
# El predicado
# =========================================================================
def test_predicado_abierto_dentro_de_la_ventana(db_session, make_cohort, cerrar_convocatorias):
    cerrar_convocatorias()
    make_cohort()                                  # hoy 00:00 .. +30 días

    assert CohortService.student_writes_open(db_session) is True


def test_predicado_cerrado_pasada_la_fecha(db_session, make_cohort, cerrar_convocatorias):
    make_cohort()
    cerrar_convocatorias()

    assert CohortService.student_writes_open(db_session) is False


def test_predicado_status_closed_no_cuenta_aunque_este_en_fechas(
        db_session, make_cohort, cerrar_convocatorias):
    cerrar_convocatorias()
    make_cohort(status="closed")

    assert CohortService.student_writes_open(db_session) is False


def test_predicado_la_siguiente_no_abre_antes_de_tiempo(
        db_session, make_cohort, cerrar_convocatorias):
    cerrar_convocatorias()
    ahora = db_now()
    make_cohort(opens_at=ahora + timedelta(days=1), closes_at=ahora + timedelta(days=10))

    assert CohortService.student_writes_open(db_session) is False


def test_predicado_cuenta_el_ultimo_minuto(db_session, make_cohort):
    """Lejos de cualquier convocatoria real: 2035."""
    make_cohort(opens_at=datetime(2035, 1, 1), closes_at=datetime(2035, 1, 31, 23, 59))

    assert CohortService.student_writes_open(
        db_session, now=datetime(2035, 1, 31, 23, 59, 30)) is True
    assert CohortService.student_writes_open(
        db_session, now=datetime(2035, 2, 1, 0, 0)) is False


def test_predicado_proceso_de_convocatoria_vieja_se_desbloquea_con_la_nueva(
        db_session, make_student, make_process, make_cohort, cerrar_convocatorias):
    """Un reanudado conserva su `cohort_id` viejo: lo que abre es la nueva."""
    make_process(make_student())
    cerrar_convocatorias()
    assert CohortService.student_writes_open(db_session) is False

    make_cohort()

    assert CohortService.student_writes_open(db_session) is True


# =========================================================================
# El router del alumno
# =========================================================================
def test_post_bloqueado_400_con_el_aviso(esc, client_as, cerrar_convocatorias):  # noqa: F811
    student, _proc = esc()
    cerrar_convocatorias()

    resp = client_as(student).post(f"{DOCS}/birth_certificate", files={"archivo": PDF})

    assert resp.status_code == 400, resp.text[:300]
    assert _msg(resp) == MSG


def test_post_sin_candado_sigue_subiendo(esc, client_as):  # noqa: F811
    """Discriminador: con la convocatoria abierta la misma subida pasa."""
    student, _proc = esc()

    resp = client_as(student).post(f"{DOCS}/birth_certificate", files={"archivo": PDF})

    assert resp.status_code == 200, resp.text[:300]
    assert "X-Tt-Error" not in resp.headers


def test_censo_toda_ruta_no_get_del_alumno_queda_bloqueada(client, cerrar_convocatorias):
    """Toda ruta de escritura del router, la de hoy y la que se agregue."""
    from itcj2.apps.titulatec.pages.student import router

    cerrar_convocatorias()
    escrituras = [(m, r.path) for r in router.routes if isinstance(r, APIRoute)
                  for m in r.methods if m not in ("GET", "HEAD", "OPTIONS")]
    assert len(escrituras) >= 7, escrituras

    for metodo, ruta in escrituras:
        url = "/titulatec" + re.sub(r"\{[^}]+\}", "1", ruta)
        resp = client.request(metodo, url)
        assert resp.status_code == 400, (metodo, url, resp.status_code)
        assert _msg(resp) == MSG, (metodo, url)


def test_get_documentos_con_candado_muestra_aviso_sin_subida(
        esc, client_as, cerrar_convocatorias):  # noqa: F811
    student, _proc = esc()
    cerrar_convocatorias()

    resp = client_as(student).get(DOCS)

    assert resp.status_code == 200
    assert MSG in resp.text
    assert 'hx-post="/titulatec/student/documents/' not in resp.text


def test_get_documentos_sin_candado_sin_aviso(esc, client_as):  # noqa: F811
    student, _proc = esc()

    resp = client_as(student).get(DOCS)

    assert MSG not in resp.text
    assert 'hx-post="/titulatec/student/documents/' in resp.text


def test_documentos_con_candado_sin_borrar_pero_con_el_motivo_del_rechazo(
        esc, client_as, make_document, cerrar_convocatorias):  # noqa: F811
    """Ver es consultar: el motivo del rechazo sigue; borrar y re-subir, no."""
    student, proc = esc()
    make_document(proc, type_code="birth_certificate", review_status="pending")
    doc = make_document(proc, type_code="curp", review_status="rejected")
    doc.review_note = "Ilegible, escanéala de nuevo"
    cli = client_as(student)
    assert 'hx-delete="' in cli.get(DOCS).text            # discriminador

    cerrar_convocatorias()
    html = cli.get(DOCS).text

    assert 'hx-delete="' not in html
    assert 'hx-post="/titulatec/student/documents/' not in html
    assert "Ilegible, escanéala de nuevo" in html


def test_formato_b_con_candado_vuelve_al_tablero(
        db_session, seed_phase_defs, make_student, make_process, client_as,
        cerrar_convocatorias):
    """Nada que llenar, y el GET no debe crear la fila del Formato B.

    Tablero SIN `?fase=`: esa es la redirección de la guarda de fase/corte, así
    que la igualdad exacta prueba que cortó el candado y no la otra guarda.
    """
    from itcj2.apps.titulatec.models import FormatB

    seed_phase_defs()
    student = make_student(perm_codes=("titulatec.dashboard.student",
                                       "titulatec.format_b.page.fill"))
    proc = make_process(student, current_phase=3)
    cerrar_convocatorias()

    resp = client_as(student).get("/titulatec/student/formato-b", follow_redirects=False)

    assert resp.status_code == 302
    assert resp.headers["location"] == "/titulatec/student/dashboard"
    assert db_session.query(FormatB).filter_by(process_id=proc.id).count() == 0


def test_cita_con_candado_sin_selector_de_horas(escena, client_as, cerrar_convocatorias):  # noqa: F811
    cli = client_as(escena["alumno"])
    assert f'hx-post="{AGENDAR}"' in cli.get(CITA).text     # discriminador

    cerrar_convocatorias()
    resp = cli.get(CITA)

    assert resp.status_code == 200
    assert MSG in resp.text
    assert f'hx-post="{AGENDAR}"' not in resp.text
    assert "Te toca agendar" not in resp.text
