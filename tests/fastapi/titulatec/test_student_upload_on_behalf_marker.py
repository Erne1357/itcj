"""El slot del egresado marca «Subido por Servicios Escolares» (spec 2026-12-03, C5)."""
from __future__ import annotations

from types import SimpleNamespace
from urllib.parse import unquote

from itcj2.apps.titulatec.pages.student import _slot_ctx


def _doc(uploaded_by):
    return SimpleNamespace(review_status="approved", review_note=None, original_name="a.pdf",
                           mime_type="application/pdf", size_bytes=10, version=1,
                           uploaded_by_id=uploaded_by)


def test_by_staff_en_el_contexto_del_slot():
    dtype = SimpleNamespace(code="curp", name="CURP", file_kind="pdf")
    assert _slot_ctx(dtype, _doc(99), student_id=7)["by_staff"] is True
    assert _slot_ctx(dtype, _doc(7), student_id=7)["by_staff"] is False
    assert _slot_ctx(dtype, None, student_id=7)["by_staff"] is False
    assert _slot_ctx(dtype, _doc(99))["by_staff"] is False  # sin student_id: sin marca


def test_el_slot_renderizado_dice_quien_lo_subio():
    from pathlib import Path
    html = (Path(__file__).resolve().parents[3] / "itcj2/apps/titulatec/templates/titulatec"
            / "partials/document_slot.html").read_text(encoding="utf-8")
    assert "{% if by_staff %}" in html and "Subido por Servicios Escolares" in html


# ---------------------------------------------------------------------------
# Revisión final (2026-12-03): lo que subió SE y sigue aprobado es de solo
# lectura para el egresado en la fase 01; si se rechaza, vuelve a ser suyo.
# ---------------------------------------------------------------------------
import pytest  # noqa: E402

from tests.fastapi.titulatec.test_student_phase_guard import (  # noqa: E402
    STUDENT_ALL_PERMS,
)


@pytest.fixture()
def con_doc_de_se(db_session, seed_phase_defs, seed_document_types, make_cohort,
                  make_student, make_process, make_document, make_user, tmp_path,
                  monkeypatch):
    monkeypatch.setattr("itcj2.apps.titulatec.utils.storage._base", lambda: tmp_path)

    def _build(review_status="approved"):
        seed_phase_defs()
        seed_document_types()
        student = make_student(perm_codes=STUDENT_ALL_PERMS)
        proc = make_process(student, cohort=make_cohort(), current_phase=1)
        jefa = make_user(first_name="JEFA", last_name="SE")
        doc = make_document(proc, type_code="curp", review_status=review_status,
                            uploaded_by=jefa.id)
        dest = tmp_path / doc.file_path
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"%PDF-1.4 prueba")
        return student, proc
    return _build


def _curp(db, pid):
    from itcj2.apps.titulatec.models import Document
    db.expire_all()
    return db.query(Document).filter_by(process_id=pid, type_code="curp").first()


def test_slot_de_solo_lectura_si_lo_subio_se_y_esta_aprobado():
    dtype = SimpleNamespace(code="curp", name="CURP", file_kind="pdf")
    assert _slot_ctx(dtype, _doc(99), student_id=7)["readonly"] is True
    assert _slot_ctx(dtype, _doc(7), student_id=7)["readonly"] is False
    rechazado = _doc(99)
    rechazado.review_status = "rejected"
    assert _slot_ctx(dtype, rechazado, student_id=7)["readonly"] is False


def test_el_egresado_no_borra_lo_que_subio_se(con_doc_de_se, client_as, db_session):
    student, proc = con_doc_de_se()
    resp = client_as(student).delete("/titulatec/student/documents/curp")
    assert resp.status_code == 400
    assert "Servicios Escolares" in unquote(resp.headers.get("X-Tt-Error", ""))
    assert _curp(db_session, proc.id) is not None


def test_el_egresado_no_pisa_lo_que_subio_se(con_doc_de_se, client_as, db_session):
    student, proc = con_doc_de_se()
    resp = client_as(student).post("/titulatec/student/documents/curp",
                                   files={"archivo": ("c.pdf", b"%PDF-1.4 x", "application/pdf")})
    assert resp.status_code == 400
    doc = _curp(db_session, proc.id)
    assert doc.review_status == "approved" and doc.uploaded_by_id != student.id


def test_rechazado_vuelve_a_ser_del_egresado(con_doc_de_se, client_as, db_session):
    student, proc = con_doc_de_se(review_status="rejected")
    resp = client_as(student).delete("/titulatec/student/documents/curp")
    assert resp.status_code == 200
    assert _curp(db_session, proc.id) is None


def test_la_linea_de_tiempo_no_dice_subiste(db_session, seed_phase_defs,
                                            seed_document_types, make_cohort,
                                            make_student, make_process, client_as):
    from itcj2.apps.titulatec.models import ProcessEvent
    seed_phase_defs()
    seed_document_types()
    student = make_student(perm_codes=STUDENT_ALL_PERMS)
    proc = make_process(student, cohort=make_cohort(), current_phase=1)
    db_session.add(ProcessEvent(process_id=proc.id, phase_number=1,
                                event_type="document_uploaded",
                                payload={"type_code": "curp", "by_staff": True}))
    db_session.flush()
    html = client_as(student).get("/titulatec/student/dashboard").text
    assert "Servicios Escolares subió un documento por ti" in html
