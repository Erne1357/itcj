"""Markup de la tarjeta de ticket: sin botones dentro del enlace y dashboard sin style inline."""
import re
from pathlib import Path

from itcj2.templates import templates

_TICKET = {"id": 7, "ticket_number": "HD-2026-007", "status": "ASSIGNED", "area": "SOPORTE",
           "priority": "MEDIA", "title": "Falla", "description": "d", "created_at": None}
_BASE = Path(__file__).resolve().parents[3] / "itcj2/apps/helpdesk/templates/helpdesk"


def _card(**kw):
    mod = templates.env.get_template("helpdesk/_components/ticket_card.html").module
    return str(mod.ticket_card(_TICKET, **kw))


def test_tarjeta_con_acciones_no_anida_botones_en_enlace():
    html = _card(href="/help-desk/user/tickets/7?from=technician", actions="<button>Iniciar</button>")
    assert html.lstrip().startswith('<div class="hd-ticket-card')
    assert "stretched-link" in html
    for enlace in re.findall(r"<a\b.*?</a>", html, re.S):
        assert "<button" not in enlace
    assert "stopPropagation" not in html


def test_tarjeta_sin_href_no_tiene_enlace():
    html = _card(actions="<button>Asignar</button>")
    assert "<a " not in html and "stretched-link" not in html


def test_dashboard_sin_style_inline():
    src = (_BASE / "technician/dashboard.html").read_text(encoding="utf-8")
    contenido = src.split("{% block content %}")[1].split("{% endblock %}")[0]
    assert 'style="' not in contenido
