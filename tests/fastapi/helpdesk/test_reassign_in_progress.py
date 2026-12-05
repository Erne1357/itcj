"""Reasignar tickets EN PROCESO: vuelven a ASSIGNED con el nuevo técnico, avisan a
nuevo + anterior + solicitante (sin duplicar) y el nuevo técnico sigue el ciclo normal."""
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException

from itcj2.apps.helpdesk.models.assignment import Assignment
from itcj2.apps.helpdesk.models.status_log import StatusLog
from itcj2.apps.helpdesk.services import assignment_service
from itcj2.core.models.notification import Notification

from ._catalog import ensure_helpdesk_category, ensure_helpdesk_priority, ensure_status_transition
from .test_broadcast_single_emit import (  # noqa: F401  (fixtures + helpers)
    _grant_role, _jwt_cookie, _ticket, _user, client, fake_emit,
)

URL = "/api/help-desk/v2/assignments/{}/reassign"


@pytest.fixture()
def escenario(db_session):
    """Ticket IN_PROGRESS de tech1; tech2 disponible; admin como actor."""
    requester = _user(db_session, "ReqRip")
    tech1 = _user(db_session, "Tech1Rip")
    tech2 = _user(db_session, "Tech2Rip")
    admin = _user(db_session, "AdminRip")
    for t in (tech1, tech2):
        _grant_role(db_session, t, "tech_soporte")
    category = ensure_helpdesk_category(db_session, area="SOPORTE")
    ensure_helpdesk_priority(db_session, "MEDIA")
    ticket = _ticket(db_session, "RIP-1", requester, category, area="SOPORTE")
    assignment_service.assign_ticket(
        db_session, ticket_id=ticket.id, assigned_by_id=admin.id, assigned_to_user_id=tech1.id)
    ticket.status = "IN_PROGRESS"
    db_session.commit()
    return dict(requester=requester, tech1=tech1, tech2=tech2, admin=admin, ticket=ticket, category=category)


def _reasignar_api(client, e, to=None):
    return client.post(
        URL.format(e["ticket"].id),
        json={"assigned_to_user_id": (to or e["tech2"]).id},
        headers=_jwt_cookie(e["admin"].id, role="admin"),
    )


def _notifs(db, user):
    return db.query(Notification).filter_by(user_id=user.id, type="TICKET_REASSIGNED").all()


def test_reasignar_en_proceso_vuelve_a_asignado(db_session, escenario):
    e = escenario
    assignment_service.reassign_ticket(
        db_session, e["ticket"].id, e["admin"].id, assigned_to_user_id=e["tech2"].id)
    db_session.refresh(e["ticket"])
    assert e["ticket"].status == "ASSIGNED"
    assert e["ticket"].assigned_to_user_id == e["tech2"].id
    old = db_session.query(Assignment).filter_by(
        ticket_id=e["ticket"].id, assigned_to_user_id=e["tech1"].id).one()
    assert old.unassigned_at is not None
    log = db_session.query(StatusLog).filter_by(ticket_id=e["ticket"].id).order_by(StatusLog.id.desc()).first()
    assert (log.from_status, log.to_status) == ("IN_PROGRESS", "ASSIGNED")


def test_reasignar_al_mismo_tecnico_400(db_session, escenario):
    e = escenario
    with pytest.raises(HTTPException) as exc:
        assignment_service.reassign_ticket(
            db_session, e["ticket"].id, e["admin"].id, assigned_to_user_id=e["tech1"].id)
    assert exc.value.status_code == 400
    db_session.refresh(e["ticket"])
    assert e["ticket"].status == "IN_PROGRESS"


def test_reasignar_en_proceso_a_equipo(db_session, escenario):
    e = escenario
    assignment_service.reassign_ticket(
        db_session, e["ticket"].id, e["admin"].id, assigned_to_team="soporte")
    db_session.refresh(e["ticket"])
    assert e["ticket"].status == "ASSIGNED"
    assert e["ticket"].assigned_to_user_id is None
    assert e["ticket"].assigned_to_team == "soporte"


def test_asignar_no_acepta_en_proceso(db_session, escenario):
    e = escenario
    with pytest.raises(HTTPException) as exc:
        assignment_service.assign_ticket(
            db_session, e["ticket"].id, e["admin"].id, assigned_to_user_id=e["tech2"].id)
    assert exc.value.status_code == 400


def test_api_reasignar_notifica_a_tres(client, db_session, fake_emit, escenario):
    e = escenario
    assert _reasignar_api(client, e).status_code == 200
    for u in (e["tech2"], e["tech1"], e["requester"]):
        assert len(_notifs(db_session, u)) == 1, u.id


def test_api_reasignar_sin_duplicar_si_solicitante_es_anterior(client, db_session, fake_emit, escenario):
    e = escenario
    e["ticket"].requester_id = e["tech1"].id
    db_session.commit()
    assert _reasignar_api(client, e).status_code == 200
    assert len(_notifs(db_session, e["tech1"])) == 1


@pytest.mark.parametrize("habilitado", [True, False])
def test_api_correo_solo_si_habilitado(client, db_session, fake_emit, escenario, monkeypatch, habilitado):
    from itcj2.apps.helpdesk.services import assignment_email_service as svc
    from itcj2.tasks.helpdesk_tasks import send_assignment_email
    e = escenario
    monkeypatch.setattr(svc, "wants_assignment_email", lambda db, uid: habilitado)
    apply_async = MagicMock()
    monkeypatch.setattr(send_assignment_email, "apply_async", apply_async)
    assert _reasignar_api(client, e).status_code == 200
    if habilitado:
        apply_async.assert_called_once_with((e["ticket"].id, e["tech2"].id), retry=False)
    else:
        apply_async.assert_not_called()


def test_ciclo_completo_tras_reasignar(client, db_session, fake_emit, escenario):
    e = escenario
    ensure_status_transition(db_session, "ASSIGNED", "IN_PROGRESS")
    assert _reasignar_api(client, e).status_code == 200
    url = f"/api/help-desk/v2/tickets/{e['ticket'].id}/start"
    assert client.post(url, headers=_jwt_cookie(e["tech1"].id, role="admin")).status_code == 403
    r = client.post(url, headers=_jwt_cookie(e["tech2"].id, role="admin"))
    assert r.status_code == 200, r.text
    db_session.refresh(e["ticket"])
    assert e["ticket"].status == "IN_PROGRESS"

    # El anterior ya no puede resolver; el nuevo sí.
    resolve = f"/api/help-desk/v2/tickets/{e['ticket'].id}/resolve"
    body = dict(success=True, resolution_notes="Se cambió la fuente de poder", time_invested_minutes=30,
                maintenance_type="CORRECTIVO", service_origin="INTERNO")
    assert client.post(resolve, json=body, headers=_jwt_cookie(e["tech1"].id, role="admin")).status_code == 403
    db_session.refresh(e["ticket"])
    assert e["ticket"].status == "IN_PROGRESS"
    r = client.post(resolve, json=body, headers=_jwt_cookie(e["tech2"].id, role="admin"))
    assert r.status_code == 200, r.text
    db_session.refresh(e["ticket"])
    assert e["ticket"].status == "RESOLVED_SUCCESS"


def test_nota_del_log_nombra_el_equipo(db_session, escenario):
    e = escenario
    assignment_service.reassign_ticket(
        db_session, e["ticket"].id, e["admin"].id, assigned_to_team="soporte", reason="pool")
    log = db_session.query(StatusLog).filter_by(ticket_id=e["ticket"].id).order_by(StatusLog.id.desc()).first()
    assert log.notes == f"Reasignado de {e['tech1'].full_name} a equipo soporte. pool"


def test_reasignar_al_mismo_equipo_400(db_session, escenario):
    e = escenario
    assignment_service.reassign_ticket(
        db_session, e["ticket"].id, e["admin"].id, assigned_to_team="soporte")
    with pytest.raises(HTTPException) as exc:
        assignment_service.reassign_ticket(
            db_session, e["ticket"].id, e["admin"].id, assigned_to_team="soporte")
    assert exc.value.status_code == 400


def test_reasignado_a_equipo_lo_toma_el_pool(db_session, escenario):
    e = escenario
    assignment_service.reassign_ticket(
        db_session, e["ticket"].id, e["admin"].id, assigned_to_team="soporte")
    assignment_service.self_assign_ticket(db_session, e["ticket"].id, e["tech2"].id)
    db_session.refresh(e["ticket"])
    assert e["ticket"].assigned_to_user_id == e["tech2"].id
    assert e["ticket"].status == "ASSIGNED"


def test_api_reasignar_a_equipo_avisa_anterior_y_solicitante(client, db_session, fake_emit, escenario):
    e = escenario
    r = client.post(URL.format(e["ticket"].id), json={"assigned_to_team": "soporte", "reason": "pool"},
                    headers=_jwt_cookie(e["admin"].id, role="admin"))
    assert r.status_code == 200, r.text
    assert len(_notifs(db_session, e["tech1"])) == 1
    (aviso,) = _notifs(db_session, e["requester"])
    assert "equipo soporte" in aviso.body  # nunca la plantilla con `assignee` vacío
    assert _notifs(db_session, e["tech2"]) == []


def test_api_anterior_era_equipo_sin_aviso_de_anterior(client, db_session, fake_emit, escenario):
    from itcj2.sockets import helpdesk as hd_sockets
    e = escenario
    assignment_service.reassign_ticket(
        db_session, ticket_id=e["ticket"].id, reassigned_by_id=e["admin"].id, assigned_to_team="soporte")
    fake_emit.reset_mock()
    assert _reasignar_api(client, e).status_code == 200
    assert len(_notifs(db_session, e["tech2"])) == 1
    assert len(_notifs(db_session, e["requester"])) == 1
    rooms = [c.kwargs.get("to") for c in fake_emit.call_args_list]
    assert hd_sockets._tech_room(e["tech1"].id) not in rooms
