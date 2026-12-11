"""
WebSocket namespace /helpdesk para Helpdesk.

Migración de itcj/core/sockets/helpdesk.py (Flask-SocketIO sync)
a python-socketio ASGI (async nativo).

Broadcast functions: no reciben `socketio` como parámetro,
usan el `sio` global de .server directamente.
"""
import asyncio
import logging

from itcj2.core.utils.socket_auth import current_user_from_environ

from .server import sio

logger = logging.getLogger("itcj2.sockets.helpdesk")

NAMESPACE = "/helpdesk"


# ==================== Room Helpers ====================

def _ticket_room(ticket_id: int) -> str:
    return f"ticket:{ticket_id}"


def _tech_room(user_id: int) -> str:
    return f"tech:{user_id}"


def _team_room(area: str) -> str:
    return f"team:{area}"


def _admin_room() -> str:
    return "admin:all"


def _dept_room(department_id: int) -> str:
    return f"dept:{department_id}"


# ==================== ACL Helpers ====================
# Los rooms reparten título, solicitante, prioridad y área de cada ticket, así que
# unirse a uno tiene que exigir lo mismo que la API equivalente. Espejo del ACL de
# `itcj2/sockets/maint.py`. Abren su propia sesión sync; son queries por PK/índice
# que ocurren una vez por carga de página → costo despreciable.

# Quien ya ve cualquier ticket en la API (ver `ticket_service.can_user_view_ticket`).
_FULL_ACCESS_HELPDESK = {"admin", "tech_desarrollo", "tech_soporte"}

_TEAM_ROLE_BY_AREA = {"desarrollo": "tech_desarrollo", "soporte": "tech_soporte"}


def _user_helpdesk_roles(db, user_id: int) -> set:
    from itcj2.core.services.authz_service import user_roles_in_app
    try:
        return set(user_roles_in_app(db, user_id, "helpdesk"))
    except Exception:
        return set()


def _is_comp_center_secretary(db, user_id: int) -> bool:
    from itcj2.core.services.authz_service import _get_users_with_position
    try:
        return user_id in set(_get_users_with_position(db, ["secretary_comp_center"]))
    except Exception:
        return False


def _visible_dept_ids(db, user_id: int) -> set:
    """Departamentos cuyos tickets ve el usuario: su depto + su subárbol.

    Mismo cálculo que `ticket_service.list_tickets` / `can_user_view_ticket`.
    """
    from itcj2.core.services.departments_service import app_departments
    from itcj2.core.services.scope_service import subtree_scope_for

    dept_ids: set[int] = set()
    try:
        dept_ids |= {d.id for d in app_departments(db, user_id, "helpdesk")}
        dept_ids |= subtree_scope_for(db, user_id, "helpdesk", "helpdesk.tickets.api.read.subtree")
    except Exception:
        return set()
    return dept_ids


def _can_join_admin(user: dict | None) -> bool:
    """El room `admin:all` recibe TODOS los eventos de TODOS los tickets.

    Se concede a quien ya puede leer cualquier ticket por la API — admin, técnicos
    y la secretaría de centro de cómputo — porque el room no debe otorgar más que el
    endpoint equivalente, ni menos (los técnicos lo usan en /admin/tickets y
    /admin/assign-tickets, páginas a las que sí llegan por permiso).
    """
    if not user:
        return False
    if str(user.get("role")) == "admin":
        return True
    from itcj2.database import SessionLocal
    db = SessionLocal()
    try:
        uid = int(user["sub"])
        if _user_helpdesk_roles(db, uid) & _FULL_ACCESS_HELPDESK:
            return True
        return _is_comp_center_secretary(db, uid)
    finally:
        db.close()


def _can_join_dept(user: dict | None, dept_id: int) -> bool:
    """Solo el subárbol departamental que el usuario ya puede leer."""
    if not user:
        return False
    if str(user.get("role")) == "admin":
        return True
    from itcj2.database import SessionLocal
    db = SessionLocal()
    try:
        uid = int(user["sub"])
        if _user_helpdesk_roles(db, uid) & _FULL_ACCESS_HELPDESK:
            return True
        if _is_comp_center_secretary(db, uid):
            return True
        return dept_id in _visible_dept_ids(db, uid)
    finally:
        db.close()


def _can_join_team(user: dict | None, area: str) -> bool:
    """El room de equipo es la bandeja de los técnicos de ESA área."""
    if not user:
        return False
    if str(user.get("role")) == "admin":
        return True
    required = _TEAM_ROLE_BY_AREA.get(area)
    if not required:
        return False
    from itcj2.database import SessionLocal
    db = SessionLocal()
    try:
        roles = _user_helpdesk_roles(db, int(user["sub"]))
        return required in roles or "admin" in roles
    finally:
        db.close()


def _can_join_ticket(user: dict | None, ticket_id: int) -> bool:
    """Reusa can_user_view_ticket: mismo scope que la API de detalle."""
    if not user:
        return False
    if str(user.get("role")) == "admin":
        return True
    from itcj2.database import SessionLocal
    db = SessionLocal()
    try:
        from itcj2.apps.helpdesk.models.ticket import Ticket
        from itcj2.apps.helpdesk.services.ticket_service import can_user_view_ticket
        ticket = db.get(Ticket, ticket_id)
        if not ticket:
            return False
        return can_user_view_ticket(db, ticket, int(user["sub"]))
    finally:
        db.close()


# ==================== Async Broadcast Functions ====================

async def broadcast_ticket_created(ticket_data: dict, actor_id: int = None):
    """Broadcast cuando se crea un ticket nuevo.

    Exactamente UN broadcast por evento: lo dispara la capa API (await-eada,
    orden determinista), no `notification_helper` (fire-and-forget). Ver
    docstring de `broadcast_ticket_assigned` para el detalle de `actor_id`.
    """
    payload = {**ticket_data, "actor_id": actor_id}
    area = (payload.get("area") or "").lower()
    department_id = payload.get("department_id")

    if area in ("desarrollo", "soporte"):
        await sio.emit("ticket_created", payload, to=_team_room(area), namespace=NAMESPACE)
    if department_id:
        await sio.emit("ticket_created", payload, to=_dept_room(int(department_id)), namespace=NAMESPACE)
    await sio.emit("ticket_created", payload, to=_admin_room(), namespace=NAMESPACE)


async def broadcast_ticket_assigned(
    ticket_id: int, assigned_to_id: int, area: str, payload: dict, department_id: int = None,
    actor_id: int = None,
):
    """Broadcast cuando se asigna un ticket a un técnico.

    `actor_id` identifica a quien disparó la acción (el admin/secretaria que
    asignó). El cliente lo usa para ignorar el eco de su propia acción — ya
    actualizó su UI de forma optimista al recibir la respuesta HTTP.
    """
    payload = {**payload, "actor_id": actor_id}
    await sio.emit("ticket_assigned", payload, to=_tech_room(assigned_to_id), namespace=NAMESPACE)
    await sio.emit("ticket_assigned", payload, to=_ticket_room(ticket_id), namespace=NAMESPACE)
    area_lower = (area or "").lower()
    if area_lower in ("desarrollo", "soporte"):
        await sio.emit("ticket_assigned", payload, to=_team_room(area_lower), namespace=NAMESPACE)
    if department_id:
        await sio.emit("ticket_assigned", payload, to=_dept_room(int(department_id)), namespace=NAMESPACE)
    await sio.emit("ticket_assigned", payload, to=_admin_room(), namespace=NAMESPACE)


async def broadcast_ticket_reassigned(
    ticket_id: int,
    new_assigned_id: int,
    prev_assigned_id: int,
    area: str,
    payload: dict,
    department_id: int = None,
    actor_id: int = None,
):
    """Broadcast cuando se reasigna un ticket. Ver `actor_id` en `broadcast_ticket_assigned`."""
    payload = {**payload, "actor_id": actor_id}
    if new_assigned_id:
        await sio.emit("ticket_reassigned", payload, to=_tech_room(new_assigned_id), namespace=NAMESPACE)
    if prev_assigned_id:
        await sio.emit("ticket_reassigned", payload, to=_tech_room(prev_assigned_id), namespace=NAMESPACE)
    await sio.emit("ticket_reassigned", payload, to=_ticket_room(ticket_id), namespace=NAMESPACE)
    area_lower = (area or "").lower()
    if area_lower in ("desarrollo", "soporte"):
        await sio.emit("ticket_reassigned", payload, to=_team_room(area_lower), namespace=NAMESPACE)
    if department_id:
        await sio.emit("ticket_reassigned", payload, to=_dept_room(int(department_id)), namespace=NAMESPACE)
    await sio.emit("ticket_reassigned", payload, to=_admin_room(), namespace=NAMESPACE)


async def broadcast_ticket_status_changed(
    ticket_id: int, assignee_id: int, area: str, payload: dict, department_id: int = None,
    actor_id: int = None,
):
    """Broadcast cuando cambia el estado de un ticket. Ver `actor_id` en `broadcast_ticket_assigned`."""
    payload = {**payload, "actor_id": actor_id}
    await sio.emit("ticket_status_changed", payload, to=_ticket_room(ticket_id), namespace=NAMESPACE)
    if assignee_id:
        await sio.emit("ticket_status_changed", payload, to=_tech_room(assignee_id), namespace=NAMESPACE)
    area_lower = (area or "").lower()
    if area_lower in ("desarrollo", "soporte"):
        await sio.emit("ticket_status_changed", payload, to=_team_room(area_lower), namespace=NAMESPACE)
    if department_id:
        await sio.emit("ticket_status_changed", payload, to=_dept_room(int(department_id)), namespace=NAMESPACE)
    await sio.emit("ticket_status_changed", payload, to=_admin_room(), namespace=NAMESPACE)


async def broadcast_ticket_comment_added(ticket_id: int, payload: dict, actor_id: int = None, assignee_id: int = None):
    """Broadcast cuando se agrega un comentario a un ticket.

    Además del room del ticket, avisa al técnico asignado (`tech:{id}`) para que su
    dashboard refresque la bandeja de comentarios; no si él mismo es el autor.


    Único caller: `notification_helper.notify_comment_added` (fire-and-forget vía
    `_async_broadcast`). A diferencia de los demás eventos, aquí SÍ es el sitio
    correcto porque `api/comments.py::create_comment` es sync y no puede await-earlo;
    `api/ticket_comments.py` (el caller async) NO debe volver a emitirlo.
    """
    payload = {**payload, "actor_id": actor_id}
    await sio.emit("ticket_comment_added", payload, to=_ticket_room(ticket_id), namespace=NAMESPACE)
    if assignee_id and assignee_id != actor_id:
        await sio.emit("ticket_comment_added", payload, to=_tech_room(assignee_id), namespace=NAMESPACE)


async def broadcast_ticket_self_assigned(ticket_id: int, area: str, payload: dict, actor_id: int = None):
    """Broadcast cuando un técnico toma un ticket del pool del equipo."""
    payload = {**payload, "actor_id": actor_id}
    area_lower = (area or "").lower()
    if area_lower in ("desarrollo", "soporte"):
        await sio.emit("ticket_self_assigned", payload, to=_team_room(area_lower), namespace=NAMESPACE)
    await sio.emit("ticket_self_assigned", payload, to=_ticket_room(ticket_id), namespace=NAMESPACE)
    await sio.emit("ticket_self_assigned", payload, to=_admin_room(), namespace=NAMESPACE)


# ==================== Event Registration ====================

def register_helpdesk_namespace(sio_server):
    """Registra los event handlers del namespace /helpdesk."""

    @sio_server.on("connect", namespace=NAMESPACE)
    async def on_connect(sid, environ):
        user = await current_user_from_environ(environ)
        if not user:
            return False
        await sio_server.save_session(sid, {"user": user}, namespace=NAMESPACE)
        await sio_server.emit("hello", {"msg": "WS /helpdesk conectado"}, to=sid, namespace=NAMESPACE)

    @sio_server.on("disconnect", namespace=NAMESPACE)
    async def on_disconnect(sid):
        pass

    # -------- Ticket Detail Room --------

    @sio_server.on("join_ticket", namespace=NAMESPACE)
    async def on_join_ticket(sid, data):
        try:
            ticket_id = int((data or {}).get("ticket_id") or 0)
        except Exception:
            await sio_server.emit("error", {"error": "bad_payload"}, to=sid, namespace=NAMESPACE)
            return
        if ticket_id <= 0:
            await sio_server.emit("error", {"error": "invalid_ticket_id"}, to=sid, namespace=NAMESPACE)
            return
        session = await sio_server.get_session(sid, namespace=NAMESPACE)
        user = (session or {}).get("user")
        if not await asyncio.to_thread(_can_join_ticket, user, ticket_id):
            await sio_server.emit("error", {"error": "forbidden"}, to=sid, namespace=NAMESPACE)
            return
        await sio_server.enter_room(sid, _ticket_room(ticket_id), namespace=NAMESPACE)
        await sio_server.emit("joined_ticket", {"ticket_id": ticket_id}, to=sid, namespace=NAMESPACE)

    @sio_server.on("leave_ticket", namespace=NAMESPACE)
    async def on_leave_ticket(sid, data):
        try:
            ticket_id = int((data or {}).get("ticket_id") or 0)
        except Exception:
            await sio_server.emit("error", {"error": "bad_payload"}, to=sid, namespace=NAMESPACE)
            return
        if ticket_id <= 0:
            await sio_server.emit("error", {"error": "invalid_ticket_id"}, to=sid, namespace=NAMESPACE)
            return
        await sio_server.leave_room(sid, _ticket_room(ticket_id), namespace=NAMESPACE)
        await sio_server.emit("left_ticket", {"ticket_id": ticket_id}, to=sid, namespace=NAMESPACE)

    # -------- Tech Dashboard Room --------

    @sio_server.on("join_tech", namespace=NAMESPACE)
    async def on_join_tech(sid, data=None):
        session = await sio_server.get_session(sid, namespace=NAMESPACE)
        user = (session or {}).get("user")
        if not user:
            await sio_server.emit("error", {"error": "not_authenticated"}, to=sid, namespace=NAMESPACE)
            return
        user_id = user.get("sub")
        if not user_id:
            await sio_server.emit("error", {"error": "invalid_user"}, to=sid, namespace=NAMESPACE)
            return
        await sio_server.enter_room(sid, _tech_room(int(user_id)), namespace=NAMESPACE)
        await sio_server.emit("joined_tech", {"user_id": user_id}, to=sid, namespace=NAMESPACE)

    @sio_server.on("leave_tech", namespace=NAMESPACE)
    async def on_leave_tech(sid, data=None):
        session = await sio_server.get_session(sid, namespace=NAMESPACE)
        user = (session or {}).get("user")
        if not user:
            return
        user_id = user.get("sub")
        if user_id:
            await sio_server.leave_room(sid, _tech_room(int(user_id)), namespace=NAMESPACE)
            await sio_server.emit("left_tech", {"user_id": user_id}, to=sid, namespace=NAMESPACE)

    # -------- Team Room --------

    @sio_server.on("join_team", namespace=NAMESPACE)
    async def on_join_team(sid, data):
        area = (data or {}).get("area", "").lower()
        if area not in ("desarrollo", "soporte"):
            await sio_server.emit("error", {"error": "invalid_area"}, to=sid, namespace=NAMESPACE)
            return
        session = await sio_server.get_session(sid, namespace=NAMESPACE)
        user = (session or {}).get("user")
        if not await asyncio.to_thread(_can_join_team, user, area):
            await sio_server.emit("error", {"error": "forbidden"}, to=sid, namespace=NAMESPACE)
            return
        await sio_server.enter_room(sid, _team_room(area), namespace=NAMESPACE)
        await sio_server.emit("joined_team", {"area": area}, to=sid, namespace=NAMESPACE)

    @sio_server.on("leave_team", namespace=NAMESPACE)
    async def on_leave_team(sid, data):
        area = (data or {}).get("area", "").lower()
        if area not in ("desarrollo", "soporte"):
            await sio_server.emit("error", {"error": "invalid_area"}, to=sid, namespace=NAMESPACE)
            return
        await sio_server.leave_room(sid, _team_room(area), namespace=NAMESPACE)
        await sio_server.emit("left_team", {"area": area}, to=sid, namespace=NAMESPACE)

    # -------- Admin Room --------

    @sio_server.on("join_admin", namespace=NAMESPACE)
    async def on_join_admin(sid, data=None):
        session = await sio_server.get_session(sid, namespace=NAMESPACE)
        user = (session or {}).get("user")
        if not await asyncio.to_thread(_can_join_admin, user):
            await sio_server.emit("error", {"error": "forbidden"}, to=sid, namespace=NAMESPACE)
            return
        await sio_server.enter_room(sid, _admin_room(), namespace=NAMESPACE)
        await sio_server.emit("joined_admin", {}, to=sid, namespace=NAMESPACE)

    @sio_server.on("leave_admin", namespace=NAMESPACE)
    async def on_leave_admin(sid, data=None):
        await sio_server.leave_room(sid, _admin_room(), namespace=NAMESPACE)
        await sio_server.emit("left_admin", {}, to=sid, namespace=NAMESPACE)

    # -------- Department Room (para secretarias) --------

    @sio_server.on("join_dept", namespace=NAMESPACE)
    async def on_join_dept(sid, data):
        try:
            dept_id = int((data or {}).get("department_id") or 0)
        except Exception:
            await sio_server.emit("error", {"error": "bad_payload"}, to=sid, namespace=NAMESPACE)
            return
        if dept_id <= 0:
            await sio_server.emit("error", {"error": "invalid_department_id"}, to=sid, namespace=NAMESPACE)
            return
        session = await sio_server.get_session(sid, namespace=NAMESPACE)
        user = (session or {}).get("user")
        if not await asyncio.to_thread(_can_join_dept, user, dept_id):
            await sio_server.emit("error", {"error": "forbidden"}, to=sid, namespace=NAMESPACE)
            return
        await sio_server.enter_room(sid, _dept_room(dept_id), namespace=NAMESPACE)
        await sio_server.emit("joined_dept", {"department_id": dept_id}, to=sid, namespace=NAMESPACE)

    @sio_server.on("leave_dept", namespace=NAMESPACE)
    async def on_leave_dept(sid, data):
        try:
            dept_id = int((data or {}).get("department_id") or 0)
        except Exception:
            await sio_server.emit("error", {"error": "bad_payload"}, to=sid, namespace=NAMESPACE)
            return
        if dept_id <= 0:
            await sio_server.emit("error", {"error": "invalid_department_id"}, to=sid, namespace=NAMESPACE)
            return
        await sio_server.leave_room(sid, _dept_room(dept_id), namespace=NAMESPACE)
        await sio_server.emit("left_dept", {"department_id": dept_id}, to=sid, namespace=NAMESPACE)
