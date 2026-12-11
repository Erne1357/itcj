"""Bandeja de comentarios sin leer del técnico (`CommentInboxService`).

Se alimenta de los `core_notifications` tipo TICKET_COMMENT. Las filas las
siembra cada test dentro de la transacción del arnés (se revierte) y se afirma
solo sobre ellas: dev comparte BD con datos reales.
"""
import time
from datetime import datetime, timedelta

import jwt
import pytest
from fastapi.testclient import TestClient

import itcj2.models  # noqa: F401
from itcj2.apps.helpdesk.models.comment import Comment
from itcj2.apps.helpdesk.models.ticket import Ticket
from itcj2.apps.helpdesk.services.comment_inbox_service import CommentInboxService
from itcj2.config import get_settings
from itcj2.core.models.app import App
from itcj2.core.models.notification import Notification
from itcj2.core.models.role import Role
from itcj2.core.models.user import User
from itcj2.core.models.user_app_role import UserAppRole
from itcj2.database import get_db
from itcj2.main import create_app

from ._catalog import ensure_helpdesk_category, ensure_helpdesk_priority

HORA = datetime(2026, 3, 1, 12, 0)


@pytest.fixture()
def client(db_session, monkeypatch):
    # El push por socket no es lo que se prueba aquí.
    monkeypatch.setattr("itcj2.core.api.notifications._push_counts_to_user", lambda *a, **k: None)
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db_session
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def _cookie(user_id):
    now = int(time.time())
    payload = {"sub": str(user_id), "role": None, "cn": None, "name": "Test",
               "iat": now, "exp": now + 24 * 3600}
    token = jwt.encode(payload, get_settings().SECRET_KEY, algorithm="HS256")
    return {"Cookie": f"itcj_token={token}"}


def _commit(db, obj):
    db.add(obj)
    db.commit()
    db.refresh(obj)
    return obj


def _dar_rol_tecnico(db, user):
    app = db.query(App).filter_by(key="helpdesk").first()
    role = db.query(Role).filter_by(name="tech_soporte").first() or _commit(db, Role(name="tech_soporte"))
    db.add(UserAppRole(user_id=user.id, app_id=app.id, role_id=role.id))
    db.commit()


class _Mundo:
    def __init__(self, db):
        ensure_helpdesk_priority(db, "MEDIA")
        self.db = db
        self.cat = ensure_helpdesk_category(db, code="ci_cat", area="SOPORTE")
        self.tech = _commit(db, User(first_name="Tec", last_name="Ci", is_active=True))
        self.otro = _commit(db, User(first_name="Otro", last_name="Ci", is_active=True))
        self.req = _commit(db, User(first_name="Req", last_name="Ci", is_active=True))
        self.n = 0
        _dar_rol_tecnico(db, self.tech)

    def ticket(self, status, user="tech"):
        self.n += 1
        u = getattr(self, user) if user else None
        return _commit(self.db, Ticket(
            ticket_number=f"TKCI-{self.n:04d}", requester_id=self.req.id, area="SOPORTE",
            category_id=self.cat.id, priority="MEDIA", title=f"ticket ci {self.n}",
            description="d", status=status, assigned_to_user_id=u.id if u else None,
            created_by_id=self.req.id, updated_by_id=self.req.id, created_at=HORA))

    def aviso(self, ticket, *, minutos=0, to="tech", tipo="TICKET_COMMENT", leido=False,
              content="hola", interno=False, borrar=False):
        """Comentario del solicitante + aviso para `to`. Devuelve (comentario, aviso)."""
        c = _commit(self.db, Comment(ticket_id=ticket.id, author_id=self.req.id, content=content,
                                     is_internal=interno, created_at=HORA - timedelta(minutes=minutos)))
        n = _commit(self.db, Notification(
            user_id=getattr(self, to).id, app_name="helpdesk", type=tipo, title="t",
            data={"ticket_id": ticket.id, "comment_id": c.id}, is_read=leido,
            read_at=HORA if leido else None, ticket_id=ticket.id))
        if borrar:
            self.db.delete(c)
            self.db.commit()
        return c, n


def test_bandeja_solo_mis_tickets_en_estados_del_alcance(db_session):
    m = _Mundo(db_session)
    dentro = [m.ticket(s) for s in ("ASSIGNED", "IN_PROGRESS", "RESOLVED_SUCCESS", "RESOLVED_FAILED")]
    for t in dentro:
        m.aviso(t)
    for s in ("CLOSED", "CANCELED", "PENDING"):
        m.aviso(m.ticket(s))
    m.aviso(m.ticket("ASSIGNED", user="otro"))                       # ticket de otro técnico
    m.aviso(m.ticket("ASSIGNED"), to="otro")                         # aviso de otro usuario
    m.aviso(m.ticket("ASSIGNED"), leido=True)                        # ya leído
    m.aviso(m.ticket("ASSIGNED"), tipo="TICKET_ASSIGNED")            # otro tipo

    inbox = CommentInboxService.inbox(db_session, m.tech.id)
    assert {r["ticket_id"] for r in inbox["rows"]} == {t.id for t in dentro}
    assert inbox["total"] == 4


def test_bandeja_agrupa_cuenta_y_ordena(db_session):
    m = _Mundo(db_session)
    a, b = m.ticket("ASSIGNED"), m.ticket("IN_PROGRESS")
    m.aviso(a, minutos=30, content="viejo")
    m.aviso(a, minutos=5, content="medio")
    ultimo, _ = m.aviso(a, minutos=1, content="el último", interno=True)
    m.aviso(b, minutos=10, content="de b")

    inbox = CommentInboxService.inbox(db_session, m.tech.id)
    assert [r["ticket_id"] for r in inbox["rows"]] == [a.id, b.id]
    fila = inbox["rows"][0]
    assert fila["unread"] == 3 and fila["ticket_number"] == a.ticket_number
    assert fila["title"] == a.title and fila["status"] == "ASSIGNED"
    lc = fila["last_comment"]
    assert (lc["id"], lc["content"], lc["is_internal"]) == (ultimo.id, "el último", True)
    assert lc["created_at"] == ultimo.created_at
    assert lc["author_name"] == m.req.full_name
    assert inbox["total"] == 4
    assert CommentInboxService.unread_map(inbox) == {a.id: 3, b.id: 1}


def test_comentario_borrado_no_cuenta(db_session):
    m = _Mundo(db_session)
    t = m.ticket("ASSIGNED")
    m.aviso(t, borrar=True)
    m.aviso(t, minutos=1)
    inbox = CommentInboxService.inbox(db_session, m.tech.id)
    assert inbox["total"] == 1 and inbox["rows"][0]["unread"] == 1


def test_comment_id_invalido_no_rompe(db_session):
    m = _Mundo(db_session)
    t = m.ticket("ASSIGNED")
    for data in ({}, {"comment_id": "x"}):
        _commit(db_session, Notification(user_id=m.tech.id, app_name="helpdesk", type="TICKET_COMMENT",
                                         title="t", data=data, ticket_id=t.id))
    inbox = CommentInboxService.inbox(db_session, m.tech.id)
    assert inbox == {"rows": [], "total": 0}


def test_ticket_reasignado_sale_de_mi_bandeja(db_session):
    m = _Mundo(db_session)
    t = m.ticket("ASSIGNED")
    m.aviso(t)
    assert CommentInboxService.inbox(db_session, m.tech.id)["total"] == 1
    t.assigned_to_user_id = m.otro.id
    db_session.commit()
    assert CommentInboxService.inbox(db_session, m.tech.id) == {"rows": [], "total": 0}


def test_mark_read_por_ticket_y_aislamiento(client, db_session):
    m = _Mundo(db_session)
    t, otro_t = m.ticket("ASSIGNED"), m.ticket("ASSIGNED")
    _, n1 = m.aviso(t)
    _, n2 = m.aviso(t, minutos=1)
    _, n_otro_ticket = m.aviso(otro_t)
    _, n_otro_tipo = m.aviso(t, tipo="TICKET_ASSIGNED")
    _, n_otro_user = m.aviso(t, to="otro")

    r = client.post(f"/api/help-desk/v2/tickets/{t.id}/comments/read", headers=_cookie(m.tech.id))
    assert r.status_code == 200, r.text
    assert r.json() == {"success": True, "count": 2}

    for n in (n1, n2, n_otro_ticket, n_otro_tipo, n_otro_user):
        db_session.refresh(n)
    assert n1.is_read and n2.is_read and n1.read_at is not None
    assert not n_otro_ticket.is_read and not n_otro_tipo.is_read and not n_otro_user.is_read


def test_mark_read_todo_respeta_alcance(client, db_session):
    m = _Mundo(db_session)
    _, dentro = m.aviso(m.ticket("ASSIGNED"))
    _, cerrado = m.aviso(m.ticket("CLOSED"))

    r = client.post("/api/help-desk/v2/comments/inbox/read", headers=_cookie(m.tech.id))
    assert r.status_code == 200, r.text
    assert r.json() == {"success": True, "count": 1}
    db_session.refresh(dentro)
    db_session.refresh(cerrado)
    assert dentro.is_read and not cerrado.is_read


def test_fila_desaparecida_entre_sentencias_se_omite(db_session, monkeypatch):
    """Si entre las 2 sentencias el ticket se lee/cierra, no hay KeyError: se omite la fila."""
    m = _Mundo(db_session)
    m.aviso(m.ticket("ASSIGNED"))
    real = db_session.execute
    llamadas = []

    def execute(stmt, *a, **k):
        llamadas.append(1)
        return [] if len(llamadas) == 2 else real(stmt, *a, **k)

    monkeypatch.setattr(db_session, "execute", execute)
    assert CommentInboxService.inbox(db_session, m.tech.id) == {"rows": [], "total": 0}
    assert len(llamadas) == 2  # la 2.ª sentencia sí se ejecutó


@pytest.mark.parametrize("url, metodo", [
    ("/api/help-desk/v2/comments/inbox/read", "post"),
    ("/api/help-desk/v2/tickets/{tid}/comments/read", "post"),
])
def test_marcar_leido_sincroniza_campana_solo_si_hubo_cambios(client, db_session, monkeypatch, url, metodo):
    from unittest.mock import Mock
    push = Mock()
    monkeypatch.setattr("itcj2.core.api.notifications._push_counts_to_user", push)
    m = _Mundo(db_session)
    t = m.ticket("ASSIGNED")
    m.aviso(t)
    url = url.format(tid=t.id)

    assert getattr(client, metodo)(url, headers=_cookie(m.tech.id)).json()["count"] == 1
    push.assert_called_once_with(db_session, m.tech.id)
    push.reset_mock()
    assert getattr(client, metodo)(url, headers=_cookie(m.tech.id)).json()["count"] == 0
    push.assert_not_called()


@pytest.mark.parametrize("asignado", [True, False])
def test_crear_comentario_emite_con_assignee_id(client, db_session, monkeypatch, asignado):
    from unittest.mock import AsyncMock

    from itcj2.sockets import helpdesk as hd_sockets

    mock_broadcast = AsyncMock()
    monkeypatch.setattr(hd_sockets, "broadcast_ticket_comment_added", mock_broadcast)
    m = _Mundo(db_session)
    t = m.ticket("ASSIGNED" if asignado else "PENDING", user="tech" if asignado else None)
    now = int(time.time())
    token = jwt.encode({"sub": str(m.req.id), "role": "admin", "cn": None, "name": "Test",
                        "iat": now, "exp": now + 3600}, get_settings().SECRET_KEY, algorithm="HS256")
    r = client.post(f"/api/help-desk/v2/comments/ticket/{t.id}",
                    json={"content": "Comentario de prueba suficientemente largo", "is_internal": False},
                    headers={"Cookie": f"itcj_token={token}"})
    assert r.status_code == 201, r.text
    mock_broadcast.assert_called_once()
    assert mock_broadcast.call_args.kwargs["assignee_id"] == (m.tech.id if asignado else None)


# ---------------------------------------------------------------- socket

def _emit_comentario(monkeypatch, **kw):
    import asyncio
    from unittest.mock import AsyncMock

    from itcj2.sockets import helpdesk as hd_sockets

    emit = AsyncMock()
    monkeypatch.setattr(hd_sockets.sio, "emit", emit)
    asyncio.run(hd_sockets.broadcast_ticket_comment_added(55, {"ticket_id": 55}, **kw))
    return [c.kwargs["to"] for c in emit.call_args_list]


def test_comentario_emite_al_room_del_tecnico_asignado(monkeypatch):
    rooms = _emit_comentario(monkeypatch, actor_id=3, assignee_id=7)
    assert sorted(rooms) == ["tech:7", "ticket:55"]


def test_no_emite_al_tecnico_si_es_el_autor(monkeypatch):
    rooms = _emit_comentario(monkeypatch, actor_id=7, assignee_id=7)
    assert rooms == ["ticket:55"]
