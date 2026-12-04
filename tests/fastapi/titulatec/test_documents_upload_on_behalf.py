"""«Subir por el egresado» en la bandeja Documentos (spec 2026-12-03, D3).

`POST /titulatec/admin/documents/{process_id}/document/subir` (`type_code` en el
form). La regla es de `DocumentService.upload_on_behalf`; aquí la ruta y la
tarjeta de subida de `documents_body.html`.
"""
from __future__ import annotations

from urllib.parse import unquote

import pytest

from tests.fastapi.titulatec._pdf_samples import small_pdf

PERM = "titulatec.document.api.upload.on_behalf"
REVIEW_PERMS = ("titulatec.document.api.approve", "titulatec.document.api.reject")
URL = "/titulatec/admin/documents/%d/document/subir"


def _msg(resp, header="X-Tt-Error") -> str:
    return unquote(resp.headers.get(header, ""))


@pytest.fixture()
def escenario(seed_phase_defs, seed_document_types, make_cohort, make_student,
              make_process, make_document, tmp_path, monkeypatch):
    monkeypatch.setattr("itcj2.apps.titulatec.utils.storage._base", lambda: tmp_path)
    monkeypatch.setattr("itcj2.apps.titulatec.services.notify.notify_student",
                        lambda db, student_id, **kw: None)

    def _nuevo(current_phase=1, program=None, status="active"):
        seed_phase_defs()
        seed_document_types()
        proc = make_process(make_student(), cohort=make_cohort(), program=program,
                            current_phase=current_phase, status=status)
        for code in ("birth_certificate", "high_school_cert"):
            make_document(proc, type_code=code, review_status="approved")
        return proc
    return _nuevo


@pytest.fixture()
def jefa(make_head):
    from tests.fastapi.titulatec.conftest import HEAD_PERMS
    return make_head(perm_codes=HEAD_PERMS + REVIEW_PERMS + (PERM,))


def _doc(db, pid, code="curp"):
    from itcj2.apps.titulatec.models import Document
    db.flush()
    db.expire_all()
    return db.query(Document).filter_by(process_id=pid, type_code=code).first()


def _subir(client, proc, code="curp", files=True, **data):
    kw = {"files": {"archivo": ("curp.pdf", small_pdf(), "application/pdf")}} if files else {}
    return client.post(URL % proc.id, data={"type_code": code, **data}, **kw)


def test_exito_sube_aprueba_y_avisa(escenario, jefa, client_as, db_session):
    proc = escenario()
    resp = _subir(client_as(jefa), proc)

    assert resp.status_code == 200, resp.text[:300]
    assert "aprobado" in _msg(resp, "X-Tt-Notice").lower()
    assert resp.headers.get("X-Tt-Notice-Kind") == "success"
    doc = _doc(db_session, proc.id)
    assert doc.review_status == "approved" and doc.uploaded_by_id == jefa.id
    assert 'id="tt-doc-review"' in resp.text


def test_sin_el_permiso_es_403(escenario, make_head, client_as, db_session):
    from tests.fastapi.titulatec.conftest import HEAD_PERMS
    proc = escenario()
    sin = make_head(perm_codes=HEAD_PERMS + REVIEW_PERMS)
    assert _subir(client_as(sin), proc).status_code == 403
    assert _doc(db_session, proc.id) is None


def test_fuera_de_alcance_es_404(escenario, make_officer, make_program, client_as, db_session):
    from tests.fastapi.titulatec.conftest import OFFICER_PERMS
    proc = escenario(program=make_program("CARRERA AJENA SUBIDA"))
    oficial, _ = make_officer([make_program("CARRERA PROPIA SUBIDA")],
                              perm_codes=OFFICER_PERMS + (PERM,))
    resp = _subir(client_as(oficial), proc)
    assert resp.status_code == 404 and "X-Tt-Error" not in resp.headers
    assert _doc(db_session, proc.id) is None


def test_sin_archivo_es_400(escenario, jefa, client_as, db_session):
    proc = escenario()
    resp = _subir(client_as(jefa), proc, files=False)
    assert resp.status_code == 400 and _msg(resp)
    assert _doc(db_session, proc.id) is None


@pytest.mark.parametrize("code", ["", "no_existe"])
def test_tipo_invalido_es_400(escenario, jefa, client_as, code):
    resp = _subir(client_as(jefa), escenario(), code=code)
    assert resp.status_code == 400 and _msg(resp)


def test_proceso_inactivo_es_400(escenario, jefa, client_as, db_session):
    proc = escenario(status="cancelled")
    resp = _subir(client_as(jefa), proc)
    assert resp.status_code == 400 and _msg(resp)
    assert _doc(db_session, proc.id) is None


def test_la_tarjeta_sale_con_permiso_aunque_falten_archivos(escenario, jefa, client_as):
    proc = escenario()
    html = client_as(jefa).get("/titulatec/admin/documents/body?selected=%d" % proc.id).text
    assert 'id="tt-upload-form"' in html
    assert 'name="type_code"' in html and "Sin enviar" in html  # curp sin subir


def test_sin_permiso_no_hay_tarjeta(escenario, make_head, client_as):
    from tests.fastapi.titulatec.conftest import HEAD_PERMS
    proc = escenario()
    sin = make_head(perm_codes=HEAD_PERMS + REVIEW_PERMS)
    html = client_as(sin).get("/titulatec/admin/documents/body?selected=%d" % proc.id).text
    assert "tt-upload-form" not in html


def test_la_bandeja_marca_lo_subido_por_servicios_escolares(escenario, jefa, client_as):
    proc = escenario()
    client = client_as(jefa)
    _subir(client, proc)
    html = client.get("/titulatec/admin/documents/body?selected=%d" % proc.id).text
    assert "Subido por Servicios Escolares" in html
