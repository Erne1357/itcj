"""El slot del egresado marca «Subido por Servicios Escolares» (spec 2026-12-03, C5)."""
from __future__ import annotations

from types import SimpleNamespace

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
