"""`/stats/technician` calcula sus cifras con agregados SQL, sin cargar el historial.

El dashboard del técnico lo pide en cada carga y en cada evento de socket; antes
traía todos los tickets resueltos del técnico (dos veces) como objetos ORM solo
para sacar dos promedios. La respuesta debe ser idéntica. Las filas las siembra
cada test (el arnés revierte) y se afirma solo sobre ellas.
"""
import re
import time
from datetime import datetime, timedelta

import jwt
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event

import itcj2.models  # noqa: F401
from itcj2.apps.helpdesk.models.ticket import Ticket
from itcj2.config import get_settings
from itcj2.core.models.user import User
from itcj2.database import get_db
from itcj2.main import create_app

from ._catalog import ensure_helpdesk_category, ensure_helpdesk_priority

URL = "/api/help-desk/v2/stats/technician"


@pytest.fixture()
def client(db_session):
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db_session
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def _cookie(user_id):
    now = int(time.time())
    payload = {"sub": str(user_id), "role": "admin", "cn": None, "name": "Test",
               "iat": now, "exp": now + 24 * 3600}
    token = jwt.encode(payload, get_settings().SECRET_KEY, algorithm="HS256")
    return {"Cookie": f"itcj_token={token}"}


def _commit(db, obj):
    db.add(obj)
    db.commit()
    db.refresh(obj)
    return obj


def _sentencias(db, fn):
    vistas = []

    def _registrar(conn, cursor, statement, *_a):
        vistas.append(" ".join(statement.split()))

    conn = db.connection()
    event.listen(conn, "before_cursor_execute", _registrar)
    try:
        resultado = fn()
    finally:
        event.remove(conn, "before_cursor_execute", _registrar)
    return vistas, resultado


_seq = [0]


def _mundo(db):
    ensure_helpdesk_priority(db, "MEDIA")
    cat = ensure_helpdesk_category(db, code="stt_cat", area="SOPORTE")
    return {
        "tech": _commit(db, User(first_name="Tec", last_name="Stt", is_active=True)),
        "req": _commit(db, User(first_name="Req", last_name="Stt", is_active=True)),
        "cat": cat,
    }


def _ticket(db, m, status, *, horas=None, rating=None):
    _seq[0] += 1
    n = _seq[0]
    creado = datetime(2026, 3, 1) + timedelta(minutes=n)
    t = Ticket(
        ticket_number=f"TKST-{n:04d}", requester_id=m["req"].id, area="SOPORTE",
        category_id=m["cat"].id, priority="MEDIA", title=f"stt {n}", description="x",
        status=status, assigned_to_user_id=m["tech"].id, created_by_id=m["req"].id,
        updated_by_id=m["req"].id, created_at=creado, rating_attention=rating,
    )
    if horas is not None:
        t.resolved_at = creado + timedelta(hours=horas)
        t.resolved_by_id = m["tech"].id
    return _commit(db, t)


def _pedir(client, m):
    r = client.get(URL, headers=_cookie(m["tech"].id))
    assert r.status_code == 200, r.text
    return r.json()["data"]


def test_stats_tecnico_mismas_cifras(client, db_session):
    m = _mundo(db_session)
    for horas, rating in ((2, 5), (4, 4), (9, 3)):
        _ticket(db_session, m, "RESOLVED_SUCCESS", horas=horas, rating=rating)
    _ticket(db_session, m, "ASSIGNED")
    _ticket(db_session, m, "IN_PROGRESS")

    data = _pedir(client, m)
    assert data["avg_resolution_hours"] == 5.0
    assert data["satisfaction_percent"] == 80.0
    assert data["assigned_count"] == 1
    assert data["in_progress_count"] == 1
    assert data["resolved_count"] == 3
    assert data["resolved_today_count"] == 0
    assert isinstance(data["avg_resolution_hours"], float)
    assert set(data) == {"assigned_count", "in_progress_count", "resolved_count",
                         "resolved_today_count", "avg_resolution_hours", "satisfaction_percent"}


def test_stats_tecnico_sin_historial_da_ceros(client, db_session):
    data = _pedir(client, _mundo(db_session))
    assert data == {"assigned_count": 0, "in_progress_count": 0, "resolved_count": 0,
                    "resolved_today_count": 0, "avg_resolution_hours": 0,
                    "satisfaction_percent": 0}
    assert type(data["avg_resolution_hours"]) is int
    assert type(data["satisfaction_percent"]) is int


def test_stats_tecnico_no_carga_tickets(client, db_session):
    m = _mundo(db_session)
    for horas, rating in ((2, 5), (4, 4), (9, 3)):
        _ticket(db_session, m, "CLOSED", horas=horas, rating=rating)
    _ticket(db_session, m, "ASSIGNED")
    headers = _cookie(m["tech"].id)
    client.get(URL, headers=headers)          # calentamiento (cachés de authz)
    db_session.expire_all()

    sentencias, r = _sentencias(db_session, lambda: client.get(URL, headers=headers))
    assert r.status_code == 200
    sobre_ticket = [s for s in sentencias if re.search(r"\bFROM helpdesk_ticket\b", s)]
    assert sobre_ticket, sentencias
    for s in sobre_ticket:
        # ninguna trae filas completas: solo agregados
        assert not re.search(r"SELECT helpdesk_ticket\.", s), s
        assert re.match(r"SELECT (count|avg)\(", s) or "count(" in s, s
