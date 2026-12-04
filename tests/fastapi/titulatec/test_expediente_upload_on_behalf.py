"""«Subir por el egresado» desde el EXPEDIENTE (spec 2026-12-03, D3).

`POST /titulatec/admin/processes/{id}/documents/{code}/subir`. La regla es de
`DocumentService.upload_on_behalf` (`test_document_upload_on_behalf.py`); aquí
solo la ruta y su pintado: permiso propio (403), alcance (404), archivo faltante
/ tipo inválido / proceso inactivo (400), éxito (expediente + `X-Tt-Notice`, el
documento aprobado) y el `<details>` solo con permiso + proceso activo.
"""
from __future__ import annotations

from urllib.parse import unquote

import pytest

from tests.fastapi.titulatec._pdf_samples import small_pdf
from tests.fastapi.titulatec.conftest import OFFICER_PERMS

PERM = "titulatec.document.api.upload.on_behalf"
URL = "/titulatec/admin/processes"
_BASE = ("birth_certificate", "curp", "high_school_cert")
EXPEDIENTE_PERMS = OFFICER_PERMS + (
    "titulatec.process.api.approve_phase", "titulatec.process.api.reject_phase",
)


def _msg(resp, header="X-Tt-Error") -> str:
    return unquote(resp.headers.get(header, ""))


def _doc(db, process_id, code="curp"):
    from itcj2.apps.titulatec.models import Document
    db.flush()
    db.expire_all()
    return db.query(Document).filter_by(process_id=process_id, type_code=code).first()


@pytest.fixture()
def caso(db_session, seed_phase_defs, seed_document_types, make_program, make_cohort,
         make_officer, make_student, make_process, make_document, tmp_path, monkeypatch):
    """Proceso en fase 1 con `birth_certificate` y `high_school_cert` aprobados y
    `curp` SIN subir."""
    monkeypatch.setattr("itcj2.apps.titulatec.utils.storage._base", lambda: tmp_path)
    monkeypatch.setattr("itcj2.apps.titulatec.services.notify.notify_student",
                        lambda db, student_id, **kw: None)

    def _build(current_phase=1, con_permiso=True, status="active"):
        seed_phase_defs()
        seed_document_types()
        prog = make_program("Ingenieria de la Subida")
        perms = EXPEDIENTE_PERMS + ((PERM,) if con_permiso else ())
        officer, _pos = make_officer([prog], perm_codes=perms)
        student = make_student(first_name="ANA", last_name="SUBIDA")
        proc = make_process(student, cohort=make_cohort(), program=prog,
                            current_phase=current_phase, status=status)
        for code in ("birth_certificate", "high_school_cert"):
            make_document(proc, type_code=code, review_status="approved")
        return {"officer": officer, "student": student, "proc": proc, "program": prog}
    return _build


def _post(client_as, esc, code="curp", files=True):
    kw = {"files": {"archivo": ("curp.pdf", small_pdf(), "application/pdf")}} if files else {}
    return client_as(esc["officer"]).post(
        f"{URL}/{esc['proc'].id}/documents/{code}/subir", **kw)


class TestRuta:
    def test_exito_sube_aprueba_y_re_renderiza(self, caso, client_as, db_session):
        esc = caso()
        resp = _post(client_as, esc)

        assert resp.status_code == 200, resp.text[:300]
        assert 'id="exp-shell"' in resp.text
        assert "aprobado" in _msg(resp, "X-Tt-Notice").lower()
        assert resp.headers.get("X-Tt-Notice-Kind") == "success"
        doc = _doc(db_session, esc["proc"].id)
        assert doc.review_status == "approved"
        assert doc.uploaded_by_id == esc["officer"].id != esc["student"].id

    def test_sin_el_permiso_es_403_y_no_escribe(self, caso, client_as, db_session):
        esc = caso(con_permiso=False)
        assert _post(client_as, esc).status_code == 403
        assert _doc(db_session, esc["proc"].id) is None

    def test_fuera_de_alcance_es_404(self, caso, client_as, db_session, make_program,
                                     make_officer):
        esc = caso()
        ajeno, _ = make_officer([make_program("Otra Carrera Ajena")],
                                perm_codes=EXPEDIENTE_PERMS + (PERM,),
                                first_name="AJENO", last_name="OTRA")
        resp = client_as(ajeno).post(
            f"{URL}/{esc['proc'].id}/documents/curp/subir",
            files={"archivo": ("c.pdf", small_pdf(), "application/pdf")})
        assert resp.status_code == 404
        assert _doc(db_session, esc["proc"].id) is None

    def test_sin_archivo_es_400(self, caso, client_as, db_session):
        esc = caso()
        resp = _post(client_as, esc, files=False)
        assert resp.status_code == 400
        assert _msg(resp)
        assert _doc(db_session, esc["proc"].id) is None

    def test_tipo_invalido_es_400(self, caso, client_as):
        esc = caso()
        resp = _post(client_as, esc, code="no_existe")
        assert resp.status_code == 400 and _msg(resp)

    def test_proceso_inactivo_es_400_y_no_escribe(self, caso, client_as, db_session):
        esc = caso(status="cancelled")
        resp = _post(client_as, esc)
        assert resp.status_code == 400 and _msg(resp)
        assert _doc(db_session, esc["proc"].id) is None


class TestPintado:
    def _panel1(self, html):
        return html.split('id="exp-panel-1"')[1].split('id="exp-fase-2"')[0]

    def test_el_form_sale_solo_con_permiso_y_proceso_activo(self, caso, client_as):
        esc = caso()
        html = client_as(esc["officer"]).get(f"{URL}/{esc['proc'].id}?fase=1").text
        assert 'id="exp-upl-det-curp"' in self._panel1(html)
        assert "Subir por el egresado" in self._panel1(html)

    def test_sin_permiso_no_hay_form(self, caso, client_as):
        esc = caso(con_permiso=False)
        html = client_as(esc["officer"]).get(f"{URL}/{esc['proc'].id}?fase=1").text
        assert "exp-upl-det-" not in html

    def test_proceso_cancelado_no_hay_form(self, caso, client_as):
        esc = caso(status="cancelled")
        html = client_as(esc["officer"]).get(f"{URL}/{esc['proc'].id}?fase=1").text
        assert "exp-upl-det-" not in html

    def test_marca_subido_por_servicios_escolares(self, caso, client_as):
        esc = caso()
        _post(client_as, esc)
        html = client_as(esc["officer"]).get(f"{URL}/{esc['proc'].id}?fase=1").text
        assert "Servicios Escolares)" in self._panel1(html)
