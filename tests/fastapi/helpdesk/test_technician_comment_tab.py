"""Pestaña, KPI y chip de comentarios sin leer en el dashboard del técnico (server-side).

Las filas las siembra cada test dentro de la transacción del arnés (se revierte).
"""
import re
import time
from datetime import datetime

import jwt
import pytest
from fastapi.testclient import TestClient

import itcj2.models  # noqa: F401
from itcj2.apps.helpdesk.models.comment import Comment
from itcj2.apps.helpdesk.models.ticket import Ticket
from itcj2.config import get_settings
from itcj2.core.models.app import App
from itcj2.core.models.notification import Notification
from itcj2.core.models.permission import Permission
from itcj2.core.models.role import Role
from itcj2.core.models.role_permission import RolePermission
from itcj2.core.models.user import User
from itcj2.core.models.user_app_role import UserAppRole
from itcj2.database import get_db
from itcj2.main import create_app

from ._catalog import ensure_helpdesk_category, ensure_helpdesk_priority

PAGE_URL = "/help-desk/technician/dashboard"
DASH_PERM = "helpdesk.dashboard.technician"


@pytest.fixture()
def client(db_session, monkeypatch):
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db_session

    class _NoClose:
        def __init__(self, inner):
            self._inner = inner

        def __getattr__(self, name):
            return getattr(self._inner, name)

        def close(self):
            pass

        def rollback(self):
            pass

    monkeypatch.setattr("itcj2.database.SessionLocal", lambda: _NoClose(db_session))
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def _commit(db, obj):
    db.add(obj)
    db.commit()
    db.refresh(obj)
    return obj


def _cookie(user_id):
    now = int(time.time())
    payload = {"sub": str(user_id), "role": None, "cn": None, "name": "Test",
               "iat": now, "exp": now + 24 * 3600}
    return {"Cookie": f"itcj_token={jwt.encode(payload, get_settings().SECRET_KEY, algorithm='HS256')}"}


class _Mundo:
    def __init__(self, db):
        ensure_helpdesk_priority(db, "MEDIA")
        self.db = db
        self.cat = ensure_helpdesk_category(db, code="ct_cat", area="SOPORTE")
        self.tech = _commit(db, User(first_name="Tec", last_name="Ct", is_active=True))
        self.req = _commit(db, User(first_name="Req", last_name="Ct", is_active=True))
        self.n = 0
        app = db.query(App).filter_by(key="helpdesk").first()
        role = db.query(Role).filter_by(name="tech_soporte").first() or _commit(db, Role(name="tech_soporte"))
        db.add(UserAppRole(user_id=self.tech.id, app_id=app.id, role_id=role.id))
        perm = db.query(Permission).filter_by(app_id=app.id, code=DASH_PERM).first() or _commit(
            db, Permission(app_id=app.id, code=DASH_PERM, name=DASH_PERM))
        if not db.query(RolePermission).filter_by(role_id=role.id, perm_id=perm.id).first():
            db.add(RolePermission(role_id=role.id, perm_id=perm.id))
        db.commit()
        self.headers = _cookie(self.tech.id)
        self.htmx = {**self.headers, "HX-Request": "true"}

    def ticket(self, status="ASSIGNED"):
        self.n += 1
        return _commit(self.db, Ticket(
            ticket_number=f"TKCT-{self.n:04d}", requester_id=self.req.id, area="SOPORTE",
            category_id=self.cat.id, priority="MEDIA", title=f"ticket ct {self.n}",
            description="d", status=status, assigned_to_user_id=self.tech.id,
            created_by_id=self.req.id, updated_by_id=self.req.id,
            created_at=datetime(2026, 3, 1)))

    def aviso(self, ticket, content="hola", interno=False):
        c = _commit(self.db, Comment(ticket_id=ticket.id, author_id=self.req.id,
                                     content=content, is_internal=interno,
                                     created_at=datetime(2026, 3, 1, 12)))
        _commit(self.db, Notification(
            user_id=self.tech.id, app_name="helpdesk", type="TICKET_COMMENT", title="x",
            data={"comment_id": c.id, "ticket_id": ticket.id}, ticket_id=ticket.id, is_read=False))


def test_fragmento_comments_pinta_filas_y_oob(client, db_session):
    m = _Mundo(db_session)
    t = m.ticket()
    m.aviso(t, content="vista previa unica")
    m.aviso(t, content="otra")
    r = client.get(f"{PAGE_URL}?tab=comments", headers=m.htmx)
    assert r.status_code == 200, r.text
    h = r.text
    assert t.ticket_number in h and "otra" in h
    assert re.search(r'id="commentsBadge"[^>]*hx-swap-oob', h)
    assert re.search(r'id="unreadCommentsCount"[^>]*hx-swap-oob', h)
    assert f'href="/help-desk/user/tickets/{t.id}?from=technician#comments"' in h
    assert f'data-mark-read="{t.id}"' in h
    for a in re.findall(r"<a\b.*?</a>", h, re.S):
        assert "data-mark-read" not in a


def test_preview_escapada(client, db_session):
    m = _Mundo(db_session)
    m.aviso(m.ticket(), content="<script>alert(1)</script>")
    h = client.get(f"{PAGE_URL}?tab=comments", headers=m.htmx).text
    assert "&lt;script&gt;" in h and "<script>alert(1)" not in h


def test_estado_vacio_comments(client, db_session):
    m = _Mundo(db_session)
    h = client.get(f"{PAGE_URL}?tab=comments", headers=m.htmx).text
    assert "hd-empty-state" in h and "tickets que tienes asignados" in h


def test_pagina_kpi_y_pestana(client, db_session):
    m = _Mundo(db_session)
    t = m.ticket()
    m.aviso(t)
    m.aviso(t)
    h = client.get(PAGE_URL, headers=m.headers).text
    assert re.search(r'id="commentsKpi"[^>]*aria-controls="comments-pane"', h)
    assert re.search(r'id="unreadCommentsCount"[^>]*>\s*2\s*<', h)
    assert h.index('id="history-tab"') < h.index('id="comments-tab"')
    assert 'id="commentsBadge"' in h and 'id="hd-tab-comments"' in h
    assert "myTicketsCount" not in h
    assert 'data-tech-area="soporte"' in h
    # Sin .nav-item: `.nav-fill .nav-item` lo estiraría como una pestaña más.
    assert re.search(r'<li class="hd-tab-divider"', h)


def test_chip_en_tarjeta(client, db_session):
    m = _Mundo(db_session)
    con, sin = m.ticket(), m.ticket()
    m.aviso(con)
    m.aviso(con)
    h = client.get(f"{PAGE_URL}?tab=assigned", headers=m.htmx).text
    cards = re.findall(r'<a class="hd-ticket-card".*?</a>', h, re.S)
    por_folio = {c: x for x in cards for c in (con.ticket_number, sin.ticket_number) if c in x}
    assert re.search(r'hd-unread-chip[^>]*>.*?</i>2 nuevos<', por_folio[con.ticket_number], re.S)
    assert "hd-unread-chip" not in por_folio[sin.ticket_number]
