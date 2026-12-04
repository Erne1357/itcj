"""La jefa de Servicios Escolares sube un documento de la fase 01 por el egresado
(spec 2026-12-03-titulatec-subida-por-jefa, D1-D4): `DocumentService.
upload_on_behalf`.

Lo que se fija aquí (parte de service; las rutas y la UI van aparte):

* fase 01 abierta: llena el espacio y queda `approved` por la jefa; el último
  que faltaba aprobado avanza la fase 1 -> 2 (mismo auto-avance que la bandeja)
  y su correo cae en el MISMO grupo `docs:` que el dictamen;
* fase ya cerrada (cotejo o liberado): versión +1, aprobado, cierra el reemplazo
  abierto (payload `replacement`), sin mover el proceso;
* un extra de posgrado dispensado (R-G) también se sube;
* proceso inexistente / no activo, tipo fuera del set, archivo de otro tipo:
  `ValueError` ASCII SIN escribir nada (ni BD ni disco);
* bitácora (`document_uploaded` + `document_approved` con `by_staff`), aviso
  in-app y fila `docs_review` con `by_staff`;
* si `approve_phase` pierde la carrera (R14), la subida igual queda.

La base de dev es compartida y trae datos reales: todo se siembra con las
fábricas del conftest y nada afirma totales de una tabla.
"""
from __future__ import annotations

import unicodedata
from datetime import datetime

import pytest

from tests.fastapi.titulatec._pdf_samples import small_pdf
from tests.fastapi.titulatec.conftest import INITIAL_DOC_TYPES, POSGRADO_DOC_TYPES

_BASE = ("birth_certificate", "high_school_cert", "curp")
_HACE_TIEMPO = datetime(2026, 10, 1, 9, 30)


# ---------------------------------------------------------------------------
# Andamiaje
# ---------------------------------------------------------------------------
@pytest.fixture(autouse=True)
def _correo_encendido(monkeypatch):
    """Encolar necesita el correo encendido; corte a T-soft en su valor por omisión."""
    from itcj2.config import get_settings

    settings = get_settings()
    monkeypatch.setattr(settings, "TITULATEC_EMAIL_ENABLED", True)
    monkeypatch.setattr(settings, "TITULATEC_HANDOFF_PHASE", 3)


@pytest.fixture()
def esc(db_session, seed_phase_defs, seed_document_types, make_cohort, make_student,
        make_process, make_document, make_user, tmp_path, monkeypatch):
    """Proceso en la fase pedida con los 3 documentos base en `estados` (None =
    sin fila). Archivos a `tmp_path`; avisos in-app registrados, no enviados."""
    seed_phase_defs()
    seed_document_types(types=INITIAL_DOC_TYPES + POSGRADO_DOC_TYPES)
    monkeypatch.setattr("itcj2.apps.titulatec.utils.storage._base", lambda: tmp_path)
    avisos = []
    monkeypatch.setattr("itcj2.apps.titulatec.services.notify.notify_student",
                        lambda db, student_id, **kw: avisos.append((student_id, kw)))
    cohort = make_cohort()
    jefa = make_user(first_name="JEFA", last_name="SUBIDA")

    def _build(current_phase=1, status="active", estados=("approved",) * 3,
               program=None, abiertos=()):
        student = make_student()
        proc = make_process(student, cohort=cohort, program=program,
                            current_phase=current_phase, status=status)
        for code, st in zip(_BASE, estados):
            if st is not None:
                make_document(proc, type_code=code, review_status=st,
                              replacement_requested_at=(
                                  _HACE_TIEMPO if code in abiertos else None))
        return proc, student

    return {"build": _build, "jefa": jefa, "avisos": avisos, "disco": tmp_path}


def _preparado(db, proc, *, file_kind="pdf", nombre="curp-escolares.pdf"):
    """Lo que la ruta calcula FUERA de la transacción (`storage.prepare_document`)."""
    from itcj2.apps.titulatec.services.document_service import DocumentService
    from itcj2.apps.titulatec.utils import storage

    if file_kind != "pdf":
        return storage.PreparedDocument(data=b"x", ext="jpg", mime_type="image/jpeg",
                                        original_name="foto.jpg", file_kind=file_kind)
    _periodo, control = DocumentService._storage_keys(db, proc)
    return storage.prepare_document(raw=small_pdf(), original_name=nombre,
                                    control_number=control, file_kind="pdf")


def _subir(db, proc, esc, code="curp", **kw):
    from itcj2.apps.titulatec.services.document_service import DocumentService
    return DocumentService.upload_on_behalf(db, proc.id, code,
                                            prepared=_preparado(db, proc, **kw),
                                            actor_id=esc["jefa"].id)


def _doc(db, process_id, code="curp"):
    """Relee la fila (flush ANTES de expirar: un cambio en memoria se vería)."""
    from itcj2.apps.titulatec.models import Document
    db.flush()
    db.expire_all()
    return db.query(Document).filter_by(process_id=process_id, type_code=code).first()


def _eventos(db, process_id, event_type):
    from itcj2.apps.titulatec.models import ProcessEvent
    return (db.query(ProcessEvent)
            .filter_by(process_id=process_id, event_type=event_type)
            .order_by(ProcessEvent.id).all())


def _correos(db, process_id):
    from itcj2.apps.titulatec.models import EmailOutbox
    db.flush()
    return (db.query(EmailOutbox).filter_by(process_id=process_id)
            .order_by(EmailOutbox.id).all())


def _nombre(db, code):
    from itcj2.apps.titulatec.models import DocumentType
    return db.query(DocumentType.name).filter_by(code=code).scalar()


def _archivos(esc):
    return [p for p in esc["disco"].rglob("*") if p.is_file()]


# ---------------------------------------------------------------------------
# Fase 01 abierta
# ---------------------------------------------------------------------------
class TestFase1Abierta:
    def test_llena_el_espacio_aprobado_y_deja_rastro(self, db_session, esc):
        proc, student = esc["build"](estados=("approved", None, None))
        jefa = esc["jefa"]

        _subir(db_session, proc, esc)

        doc = _doc(db_session, proc.id)
        assert (doc.review_status, doc.review_note, doc.reviewed_by_id,
                doc.uploaded_by_id, doc.version, doc.replacement_requested_at,
                doc.original_name, doc.phase_number) == (
            "approved", None, jefa.id, jefa.id, 1, None, "curp-escolares.pdf", 1)
        assert len(_archivos(esc)) == 1

        [sub] = _eventos(db_session, proc.id, "document_uploaded")
        [apr] = _eventos(db_session, proc.id, "document_approved")
        assert (sub.actor_id, sub.phase_number, sub.payload) == (jefa.id, 1, {
            "type_code": "curp", "original_name": "curp-escolares.pdf", "version": 1,
            "by_staff": True})
        assert (apr.actor_id, apr.phase_number, apr.payload) == (jefa.id, 1, {
            "type_code": "curp", "note": None, "by_staff": True})

        assert esc["avisos"] == [(student.id, {
            "type": "DOCUMENT_UPLOADED_BY_STAFF",
            "title": "Servicios Escolares subió un documento por ti",
            "body": f"{_nombre(db_session, 'curp')}: quedó aprobado.",
            "process_id": proc.id,
            "phase_number": 1,
        })]
        [correo] = _correos(db_session, proc.id)
        assert (correo.kind, correo.group_key, correo.payload) == (
            "docs_review", f"docs:{proc.id}",
            {"type_code": "curp", "name": _nombre(db_session, "curp"),
             "status": "approved", "note": None, "by_staff": True})

        # Falta uno: la fase sigue abierta, sin avance.
        db_session.refresh(proc)
        assert proc.current_phase == 1
        assert not _eventos(db_session, proc.id, "phase_approved")

    def test_el_ultimo_que_faltaba_pisa_el_rechazado_y_avanza_a_la_fase_2(
            self, db_session, esc):
        from itcj2.apps.titulatec.models import ProcessPhase
        proc, student = esc["build"](estados=("approved", "approved", "rejected"))

        _subir(db_session, proc, esc)

        doc = _doc(db_session, proc.id)
        assert (doc.review_status, doc.review_note, doc.version) == ("approved", None, 2)
        db_session.refresh(proc)
        assert proc.current_phase == 2
        fase1 = (db_session.query(ProcessPhase)
                 .filter_by(process_id=proc.id, phase_number=1).one())
        assert fase1.status == "approved"
        # UN grupo `docs:`: el dictamen y el avance salen en el mismo correo.
        correos = _correos(db_session, proc.id)
        assert [(c.kind, c.group_key) for c in correos] == [
            ("docs_review", f"docs:{proc.id}"), ("phase_approved", f"docs:{proc.id}")]
        assert [kw["type"] for _sid, kw in esc["avisos"]] == [
            "DOCUMENT_UPLOADED_BY_STAFF", "PHASE_APPROVED"]

    def test_si_otro_ya_avanzo_la_subida_igual_queda(self, db_session, esc, monkeypatch):
        """R14: `approve_phase` despide al segundo con ValueError; no tumba la subida."""
        from itcj2.apps.titulatec.services.phase_service import PhaseService

        def _perdio(*_a, **_k):
            raise ValueError("ya avanzo")

        monkeypatch.setattr(PhaseService, "approve_phase", staticmethod(_perdio))
        proc, _ = esc["build"](estados=("approved", "approved", None))

        doc = _subir(db_session, proc, esc)

        assert doc.review_status == "approved"
        assert _doc(db_session, proc.id).review_status == "approved"


# ---------------------------------------------------------------------------
# Fase 01 ya cerrada: reemplaza directo
# ---------------------------------------------------------------------------
class TestFaseCerrada:
    @pytest.mark.parametrize("fase", [2, 3])
    @pytest.mark.parametrize("estado, abierto", [("approved", False), ("rejected", True),
                                                 ("pending", True)])
    def test_version_mas_uno_aprobado_y_cierra_el_reemplazo(self, db_session, esc,
                                                            fase, estado, abierto):
        from itcj2.apps.titulatec.services.document_service import DocumentService
        proc, _ = esc["build"](current_phase=fase,
                               estados=("approved", "approved", estado),
                               abiertos=("curp",) if abierto else ())

        _subir(db_session, proc, esc)

        doc = _doc(db_session, proc.id)
        assert (doc.review_status, doc.version, doc.replacement_requested_at,
                doc.reviewed_by_id) == ("approved", 2, None, esc["jefa"].id)
        [apr] = _eventos(db_session, proc.id, "document_approved")
        esperado = {"type_code": "curp", "note": None, "by_staff": True}
        if abierto:
            esperado["replacement"] = True
        assert apr.payload == esperado
        assert apr.phase_number == 1                  # la fase del TIPO
        assert DocumentService.open_replacements(db_session, proc.id) == []
        db_session.refresh(proc)
        assert proc.current_phase == fase             # no mueve el proceso
        assert not _eventos(db_session, proc.id, "phase_approved")

    def test_un_extra_de_posgrado_dispensado_tambien_se_sube(self, db_session, esc,
                                                             make_program):
        """C7: R-G lo dispensaba (sin fila, fase 1 cerrada); la jefa lo sube igual."""
        proc, _ = esc["build"](current_phase=2, program=make_program(
            "Maestria Subida Jefa T1", level="maestria"))

        _subir(db_session, proc, esc, code="efirma_sat")

        doc = _doc(db_session, proc.id, "efirma_sat")
        assert (doc.review_status, doc.version) == ("approved", 1)


# ---------------------------------------------------------------------------
# Negativas: nada se escribe
# ---------------------------------------------------------------------------
class TestNegativas:
    def _sin_cambios(self, db, proc, esc):
        doc = _doc(db, proc.id)
        assert (doc.review_status, doc.version) == ("pending", 1)
        assert not _eventos(db, proc.id, "document_uploaded")
        assert not _eventos(db, proc.id, "document_approved")
        assert _correos(db, proc.id) == []
        assert esc["avisos"] == []
        assert _archivos(esc) == []

    @pytest.mark.parametrize("status", ["on_hold", "cancelled", "completed"])
    def test_proceso_no_activo(self, db_session, esc, status):
        from itcj2.apps.titulatec.services.document_service import DocumentService
        proc, _ = esc["build"](status=status, estados=("approved", "approved", "pending"))

        with pytest.raises(ValueError) as exc:
            _subir(db_session, proc, esc)

        assert str(exc.value) == DocumentService.UPLOAD_ONBEHALF_INACTIVE_MSG
        self._sin_cambios(db_session, proc, esc)

    @pytest.mark.parametrize("code", ["professional_license", "anexo_iii"])
    def test_tipo_fuera_del_set(self, db_session, esc, code):
        """Un extra de posgrado en licenciatura, o un tipo que no es de la fase 01."""
        from itcj2.apps.titulatec.services.document_service import DocumentService
        proc, _ = esc["build"](estados=("approved", "approved", "pending"))

        with pytest.raises(ValueError) as exc:
            _subir(db_session, proc, esc, code=code)

        assert str(exc.value) == DocumentService.UPLOAD_ONBEHALF_NOT_INITIAL_MSG
        self._sin_cambios(db_session, proc, esc)

    def test_archivo_preparado_para_otro_tipo(self, db_session, esc):
        from itcj2.apps.titulatec.services.document_service import DocumentService
        proc, _ = esc["build"](estados=("approved", "approved", "pending"))

        with pytest.raises(ValueError) as exc:
            _subir(db_session, proc, esc, file_kind="image")

        assert str(exc.value) == DocumentService.UPLOAD_ONBEHALF_KIND_MSG
        self._sin_cambios(db_session, proc, esc)

    def test_proceso_inexistente(self, db_session, esc):
        from itcj2.apps.titulatec.services.document_service import DocumentService
        proc, _ = esc["build"]()

        with pytest.raises(ValueError) as exc:
            DocumentService.upload_on_behalf(db_session, 987654321, "curp",
                                             prepared=_preparado(db_session, proc),
                                             actor_id=esc["jefa"].id)
        assert str(exc.value) == DocumentService.REPLACEMENT_NO_PROCESS_MSG

    def test_los_mensajes_son_ascii(self):
        """Viajan por `X-Tt-Error` (latin-1 en Starlette, UTF-8 en el TestClient)."""
        from itcj2.apps.titulatec.services.document_service import DocumentService

        mensajes = {n: getattr(DocumentService, n) for n in dir(DocumentService)
                    if n.startswith("UPLOAD_ONBEHALF_") and n.endswith("_MSG")}
        assert len(mensajes) == 3, sorted(mensajes)
        for nombre, msg in mensajes.items():
            msg.encode("latin-1")
            assert msg == unicodedata.normalize("NFKD", msg).encode(
                "ascii", "ignore").decode(), nombre
