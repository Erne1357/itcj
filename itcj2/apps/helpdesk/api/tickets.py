"""
Tickets API v2 — 8 endpoints.
Fuente: itcj/apps/helpdesk/routes/api/tickets/base.py
"""
import json
import logging

from fastapi import APIRouter, HTTPException, Request, UploadFile, File, Form
from itcj2.dependencies import DbSession, is_global_admin, require_perms
from itcj2.apps.helpdesk.schemas.tickets import (
    ResolveTicketRequest,
    RateTicketRequest,
    CancelTicketRequest,
    UpdateTicketRequest,
    SplitTicketRequest,
)

router = APIRouter(tags=["helpdesk-tickets"])
logger = logging.getLogger(__name__)


# ==================== CREAR TICKET ====================
@router.post("", status_code=201)
@router.post("/")  # Permitir también POST a /tickets/ (con barra al final) para mayor compatibilidad con clientes REST genéricos
async def create_ticket(
    request: Request,
    user: dict = require_perms("helpdesk", ["helpdesk.tickets.api.create"]),
    db: DbSession = None,
):
    from itcj2.core.services.authz_service import user_roles_in_app
    from itcj2.apps.helpdesk.services import ticket_service

    user_id = int(user["sub"])
    user_roles = user_roles_in_app(db, user_id, "helpdesk")

    content_type = request.headers.get("content-type", "")

    if "multipart/form-data" in content_type:
        form = await request.form()
        data = {}
        for key in form:
            if key in ("photo", "files") or key.startswith("custom_field_"):
                continue
            value = form[key]
            if key in ("category_id", "requester_id"):
                data[key] = int(value) if value else None
            elif key == "inventory_item_ids":
                try:
                    data[key] = json.loads(value)
                except Exception:
                    data[key] = []
            elif key == "custom_fields":
                try:
                    data["custom_fields"] = json.loads(value)
                except Exception:
                    pass
            else:
                data[key] = value

        if "inventory_item_ids[]" in form:
            ids_raw = form.getlist("inventory_item_ids[]")
            data["inventory_item_ids"] = [int(x) for x in ids_raw]

        photo_file = form.get("photo")

        custom_fields = data.get("custom_fields", {})
        custom_field_files = {}
        for key in form:
            if not key.startswith("custom_field_"):
                continue
            field_key = key.replace("custom_field_", "", 1)
            value = form[key]
            if hasattr(value, "read"):
                # Es un archivo (UploadFile) — va a custom_field_files, no a custom_fields
                custom_field_files[field_key] = value
            else:
                custom_fields[field_key] = value
    else:
        data = await request.json()
        photo_file = None
        custom_fields = data.get("custom_fields", {})
        custom_field_files = {}

    # Validar campos requeridos
    required_fields = ["area", "category_id", "title", "description"]
    missing = [f for f in required_fields if f not in data or not data[f]]
    if missing:
        raise HTTPException(400, detail={
            "error": "missing_fields",
            "message": f'Faltan campos requeridos: {", ".join(missing)}',
        })

    if len(data["title"].strip()) < 5:
        raise HTTPException(400, detail={"error": "invalid_title", "message": "El título debe tener al menos 5 caracteres"})

    if len(data["description"].strip()) < 20:
        raise HTTPException(400, detail={"error": "invalid_description", "message": "La descripción debe tener al menos 20 caracteres"})

    # Validar inventory_item_ids
    inventory_item_ids = data.get("inventory_item_ids", [])
    if inventory_item_ids:
        if not isinstance(inventory_item_ids, list):
            raise HTTPException(400, detail={"error": "invalid_equipment_format", "message": "inventory_item_ids debe ser un array"})

        from itcj2.apps.helpdesk.models import InventoryItem
        for item_id in inventory_item_ids:
            item = db.get(InventoryItem, item_id)
            if not item or not item.is_active:
                raise HTTPException(400, detail={"error": "invalid_equipment", "message": f"El equipo {item_id} no es válido"})

    # Determinar requester_id
    requester_id = data.get("requester_id")
    if requester_id and requester_id != user_id:
        can_create_for_other = False
        if "admin" in user_roles:
            can_create_for_other = True
        else:
            from itcj2.core.models.position import UserPosition
            user_positions = db.query(UserPosition).filter_by(user_id=user_id, is_active=True).all()
            for up in user_positions:
                if up.position and up.position.department and up.position.department.code == "comp_center":
                    can_create_for_other = True
                    break

        if not can_create_for_other:
            raise HTTPException(403, detail={"error": "forbidden", "message": "No tienes permiso para crear tickets para otros usuarios"})

        from itcj2.core.models.user import User
        requester = db.get(User, requester_id)
        if not requester or not requester.is_active:
            raise HTTPException(400, detail={"error": "invalid_requester", "message": "El usuario solicitante no es válido"})
    else:
        requester_id = user_id

    # Check tickets sin evaluar
    from itcj2.apps.helpdesk.models.ticket import Ticket
    MAX_UNRATED_TICKETS = 3
    unrated_count = db.query(Ticket).filter(
        Ticket.requester_id == requester_id,
        Ticket.status.in_(["RESOLVED_SUCCESS", "RESOLVED_FAILED"]),
        Ticket.rating_attention.is_(None),
    ).count()
    if unrated_count >= MAX_UNRATED_TICKETS:
        raise HTTPException(403, detail={
            "error": "ticket_creation_restricted",
            "message": f"Tienes {unrated_count} tickets sin evaluar. Debes evaluar tus tickets resueltos antes de crear uno nuevo.",
        })

    try:
        ticket = ticket_service.create_ticket(
            db,
            requester_id=requester_id,
            area=data["area"],
            category_id=data["category_id"],
            title=data["title"].strip(),
            description=data["description"].strip(),
            priority=data.get("priority", "MEDIA"),
            location=data.get("location"),
            office_folio=data.get("office_folio"),
            inventory_item_ids=inventory_item_ids,
            photo_file=photo_file,
            custom_fields=custom_fields,
            custom_field_files=custom_field_files,
            created_by_id=user_id,
        )

        logger.info(f"Ticket {ticket.ticket_number} creado por usuario {user_id}")

        from itcj2.apps.helpdesk.services.notification_helper import HelpdeskNotificationHelper
        try:
            HelpdeskNotificationHelper.notify_ticket_created(db, ticket)
            db.commit()
        except Exception as notif_error:
            logger.error(f"Error al enviar notificación de ticket creado: {notif_error}")

        try:
            from itcj2.sockets.helpdesk import broadcast_ticket_created
            await broadcast_ticket_created({
                "id": ticket.id,
                "ticket_number": ticket.ticket_number,
                "title": ticket.title,
                "area": ticket.area,
                "priority": ticket.priority,
                "status": ticket.status,
                "requester": ticket.requester.full_name if ticket.requester else "Desconocido",
                "department_id": ticket.requester_department_id,
            }, actor_id=user_id)
        except Exception as ws_err:
            logger.warning(f"WS broadcast ticket_created error: {ws_err}")

        # Asignación automática: el ticket ya está commiteado, nada de aquí puede romper el 201.
        try:
            from itcj2.apps.helpdesk.services.auto_assign_service import AutoAssignService
            if AutoAssignService.try_auto_assign(db, ticket):
                db.refresh(ticket)
                tech = ticket.assigned_to
                try:
                    HelpdeskNotificationHelper.notify_ticket_assigned(db, ticket, tech)
                    db.commit()
                except Exception as notif_error:
                    # Sin rollback la sesión queda inutilizable y el to_dict final
                    # daría 500 con el ticket ya creado (el cliente lo duplicaría).
                    db.rollback()
                    logger.error(f"Error al notificar asignación automática: {notif_error}")
                try:
                    from itcj2.sockets.helpdesk import broadcast_ticket_assigned
                    await broadcast_ticket_assigned(
                        ticket.id, ticket.assigned_to_user_id, ticket.area,
                        {
                            "ticket_id": ticket.id,
                            "ticket_number": ticket.ticket_number,
                            "title": ticket.title,
                            "assigned_to_id": ticket.assigned_to_user_id,
                            "assigned_to_name": tech.full_name if tech else None,
                            "area": ticket.area,
                            "priority": ticket.priority,
                            "status": ticket.status,
                        },
                        department_id=ticket.requester_department_id,
                        actor_id=None,
                    )
                except Exception as ws_err:
                    logger.warning(f"WS broadcast ticket_assigned (auto) error: {ws_err}")
                try:
                    from itcj2.apps.helpdesk.services.assignment_email_service import enqueue_assignment_email
                    enqueue_assignment_email(db, ticket.id, ticket.assigned_to_user_id)
                except Exception as mail_err:
                    logger.warning(f"Encolado de correo de asignación (auto) falló: {mail_err}")
        except Exception as auto_err:
            logger.error(f"Asignación automática falló para ticket {ticket.id}: {auto_err}")
            try:
                db.rollback()
            except Exception:
                pass

        try:
            db.refresh(ticket)
        except Exception:
            db.rollback()

        return {"message": "Ticket creado exitosamente", "ticket": ticket.to_dict(include_relations=True)}

    except Exception as e:
        logger.error(f"Error al crear ticket: {e}")
        raise HTTPException(500, detail={"error": "creation_failed", "message": str(e)})


# ==================== LISTAR TICKETS ====================
@router.get("")
@router.get("/")
def list_tickets(
    request: Request,
    user: dict = require_perms("helpdesk", [
        "helpdesk.tickets.api.read.own",
        "helpdesk.tickets.api.read.all",
        "helpdesk.tickets.api.read.subtree",
    ]),
    db: DbSession = None,
):
    from itcj2.core.services.authz_service import user_roles_in_app
    from itcj2.apps.helpdesk.services import ticket_service

    user_id = int(user["sub"])
    user_roles = user_roles_in_app(db, user_id, "helpdesk")

    params = request.query_params
    status = params.get("status")
    if status:
        status_list = [s.strip().upper() for s in status.split(",") if s.strip()]
        status = status_list if status_list else None

    area = params.get("area")
    priority = params.get("priority")
    assigned_to_me = params.get("assigned_to_me", "false").lower() == "true"
    assigned_to_team = params.get("assigned_to_team")
    created_by_me = params.get("created_by_me", "false").lower() == "true"
    department_id = int(params["department_id"]) if params.get("department_id") else None
    search = (params.get("search", "") or "").strip() or None
    page = int(params.get("page", "1"))
    requested_per_page = int(params.get("per_page", "20"))
    include_metrics = params.get("include_metrics", "false").lower() == "true"
    created_from = None
    if params.get("created_from"):
        from datetime import date
        try:
            created_from = date.fromisoformat(params["created_from"])
        except ValueError:
            raise HTTPException(400, detail={"error": "invalid_created_from",
                                             "message": "created_from debe ser AAAA-MM-DD"})

    if requested_per_page <= 0:
        per_page = 1000
    elif "admin" in user_roles or "tech_desarrollo" in user_roles or "tech_soporte" in user_roles:
        per_page = min(requested_per_page, 1000)
    else:
        per_page = min(requested_per_page, 100)

    try:
        result = ticket_service.list_tickets(
            db,
            user_id=user_id,
            user_roles=user_roles,
            status=status,
            area=area,
            priority=priority,
            assigned_to_me=assigned_to_me,
            assigned_to_team=assigned_to_team,
            created_by_me=created_by_me,
            department_id=department_id,
            search=search,
            page=page,
            per_page=per_page,
            include_metrics=include_metrics,
            created_from=created_from,
        )
        return result
    except Exception as e:
        logger.error(f"Error al listar tickets: {e}")
        raise HTTPException(500, detail={"error": "list_failed", "message": str(e)})


# ==================== OBTENER TICKET POR ID ====================
@router.get("/{ticket_id}")
def get_ticket(
    ticket_id: int,
    user: dict = require_perms("helpdesk", [
        "helpdesk.tickets.api.read.own",
        "helpdesk.tickets.api.read.all",
        "helpdesk.tickets.api.read.subtree",
    ]),
    db: DbSession = None,
):
    from itcj2.apps.helpdesk.services import ticket_service

    user_id = int(user["sub"])
    ticket = ticket_service.get_ticket_by_id(
        db,
        ticket_id=ticket_id,
        user_id=user_id,
        check_permissions=True,
    )

    ticket_dict = ticket.to_dict(include_relations=True)

    # Incluir materiales de almacén usados en este ticket (sin requerir permisos de warehouse)
    try:
        from itcj2.apps.warehouse.models.ticket_material import WarehouseTicketMaterial
        from itcj2.apps.warehouse.models.product import WarehouseProduct

        mats = (
            db.query(WarehouseTicketMaterial)
            .filter_by(source_app="helpdesk", source_ticket_id=ticket_id)
            .all()
        )
        materials_used = []
        for m in mats:
            product = db.get(WarehouseProduct, m.product_id)
            materials_used.append({
                "product_id": m.product_id,
                "product_code": product.code if product else None,
                "product_name": product.name if product else None,
                "unit_of_measure": product.unit_of_measure if product else None,
                "quantity_used": float(m.quantity_used),
                "added_at": m.added_at.isoformat(),
            })
        ticket_dict["materials_used"] = materials_used
    except Exception:
        ticket_dict["materials_used"] = []

    # Tickets hijos resultado de "Partir ticket" (orden por id, vía relación dinámica)
    ticket_dict["split_children"] = [
        {
            "id": child.id,
            "ticket_number": child.ticket_number,
            "title": child.title,
            "status": child.status,
        }
        for child in ticket.split_children
    ]

    return {"ticket": ticket_dict}


# ==================== INICIAR TRABAJO EN TICKET ====================
@router.post("/{ticket_id}/start")
async def start_ticket(
    ticket_id: int,
    user: dict = require_perms("helpdesk", ["helpdesk.tickets.api.resolve"]),
    db: DbSession = None,
):
    from itcj2.apps.helpdesk.services import ticket_service

    user_id = int(user["sub"])

    ticket = ticket_service.get_ticket_by_id(db, ticket_id, user_id, check_permissions=True)

    if ticket.assigned_to_user_id != user_id:
        raise HTTPException(403, detail={"error": "not_assigned", "message": "El ticket no está asignado a ti"})

    ticket = ticket_service.change_status(
        db,
        ticket_id=ticket_id,
        new_status="IN_PROGRESS",
        changed_by_id=user_id,
        notes="Técnico comenzó a trabajar en el ticket",
    )

    logger.info(f"Ticket {ticket.ticket_number} iniciado por técnico {user_id}")

    from itcj2.apps.helpdesk.services.notification_helper import HelpdeskNotificationHelper
    try:
        HelpdeskNotificationHelper.notify_ticket_in_progress(db, ticket)
        db.commit()
    except Exception as notif_error:
        logger.error(f"Error al enviar notificación de ticket iniciado: {notif_error}")

    try:
        from itcj2.sockets.helpdesk import broadcast_ticket_status_changed
        assignee_id = ticket.assigned_to_user_id if hasattr(ticket, "assigned_to_user_id") else None
        await broadcast_ticket_status_changed(
            ticket.id, assignee_id, ticket.area,
            {
                "ticket_id": ticket.id,
                "ticket_number": ticket.ticket_number,
                "old_status": "ASSIGNED",
                "new_status": "IN_PROGRESS",
                "area": ticket.area,
            },
            department_id=ticket.requester_department_id,
            actor_id=user_id,
        )
    except Exception as ws_err:
        logger.warning(f"WS broadcast ticket_status_changed (start) error: {ws_err}")

    return {"message": "Ticket iniciado exitosamente", "ticket": ticket.to_dict()}


# ==================== RESOLVER TICKET ====================
@router.post("/{ticket_id}/resolve")
async def resolve_ticket(
    ticket_id: int,
    body: ResolveTicketRequest,
    user: dict = require_perms("helpdesk", ["helpdesk.tickets.api.resolve"]),
    db: DbSession = None,
):
    from itcj2.apps.helpdesk.services import ticket_service
    from itcj2.apps.helpdesk.models.ticket import Ticket as TicketModel

    user_id = int(user["sub"])
    data = body.model_dump()

    ticket_check = db.get(TicketModel, ticket_id)
    if not ticket_check:
        raise HTTPException(404, detail={"error": "not_found", "message": "Ticket no encontrado"})

    if ticket_check.assigned_to_user_id != user_id:
        raise HTTPException(403, detail={"error": "not_assigned", "message": "El ticket no está asignado a ti"})

    required_fields = ["success", "resolution_notes", "time_invested_minutes"]
    if ticket_check.area == "SOPORTE":
        required_fields.extend(["maintenance_type", "service_origin"])

    missing = [f for f in required_fields if data.get(f) is None]
    if missing:
        raise HTTPException(400, detail={
            "error": "missing_fields",
            "message": f'Faltan campos requeridos: {", ".join(missing)}',
        })

    ticket = ticket_service.resolve_ticket(
        db,
        ticket_id=ticket_id,
        resolved_by_id=user_id,
        success=data["success"],
        resolution_notes=data["resolution_notes"],
        time_invested_minutes=data["time_invested_minutes"],
        maintenance_type=data.get("maintenance_type"),
        service_origin=data.get("service_origin"),
        observations=data.get("observations"),
    )

    logger.info(f"Ticket {ticket.ticket_number} resuelto por técnico {user_id}")

    from itcj2.apps.helpdesk.services.notification_helper import HelpdeskNotificationHelper
    try:
        HelpdeskNotificationHelper.notify_ticket_resolved(db, ticket)
        db.commit()
    except Exception as notif_error:
        logger.error(f"Error al enviar notificación de ticket resuelto: {notif_error}")

    try:
        from itcj2.sockets.helpdesk import broadcast_ticket_status_changed
        assignee_id = ticket.assigned_to_user_id if hasattr(ticket, "assigned_to_user_id") else None
        await broadcast_ticket_status_changed(
            ticket.id, assignee_id, ticket.area,
            {
                "ticket_id": ticket.id,
                "ticket_number": ticket.ticket_number,
                "old_status": "IN_PROGRESS",
                "new_status": ticket.status,
                "area": ticket.area,
            },
            department_id=ticket.requester_department_id,
            actor_id=user_id,
        )
    except Exception as ws_err:
        logger.warning(f"WS broadcast ticket_status_changed (resolve) error: {ws_err}")

    return {"message": "Ticket resuelto exitosamente", "ticket": ticket.to_dict()}


# ==================== CALIFICAR TICKET ====================
@router.post("/{ticket_id}/rate")
def rate_ticket(
    ticket_id: int,
    body: RateTicketRequest,
    user: dict = require_perms("helpdesk", [
        "helpdesk.tickets.api.read.own",
        "helpdesk.tickets.api.read.all",
        "helpdesk.tickets.api.read.subtree",
    ]),
    db: DbSession = None,
):
    from itcj2.apps.helpdesk.services import ticket_service

    user_id = int(user["sub"])

    ticket = ticket_service.rate_ticket(
        db,
        ticket_id=ticket_id,
        requester_id=user_id,
        rating_attention=body.rating_attention,
        rating_speed=body.rating_speed,
        rating_efficiency=body.rating_efficiency,
        comment=body.comment,
    )

    logger.info(f"Ticket {ticket.ticket_number} calificado")

    from itcj2.apps.helpdesk.services.notification_helper import HelpdeskNotificationHelper
    try:
        HelpdeskNotificationHelper.notify_ticket_rated(db, ticket)
        db.commit()
    except Exception as notif_error:
        logger.error(f"Error al enviar notificación de ticket calificado: {notif_error}")

    return {"message": "Ticket calificado exitosamente", "ticket": ticket.to_dict()}


# ==================== CANCELAR TICKET ====================

def _get_user_dept_code(db, user_id: int):
    """
    Retorna el Department.code del puesto activo del usuario, o None si no tiene.
    Patrón idéntico al de department_head._get_user_department_id pero devuelve el code.
    """
    from itcj2.core.models.position import UserPosition, Position
    from itcj2.core.models.department import Department

    row = (
        db.query(Department.code)
        .join(Position, Position.department_id == Department.id)
        .join(UserPosition, UserPosition.position_id == Position.id)
        .filter(
            UserPosition.user_id == user_id,
            UserPosition.is_active == True,
            Position.is_active == True,
        )
        .first()
    )
    return row[0] if row else None


def _is_helpdesk_admin(db, user: dict) -> bool:
    """Admin global del JWT o rol `admin` en helpdesk (directo o por puesto).

    El usuario `admin` de prod tiene el rol de app, no el global: mirar solo el
    JWT lo dejaba fuera.
    """
    from itcj2.core.services.authz_service import user_roles_in_app

    if is_global_admin(user):
        return True
    return "admin" in user_roles_in_app(db, int(user["sub"]), "helpdesk")


@router.post("/{ticket_id}/cancel")
async def cancel_ticket(
    ticket_id: int,
    body: CancelTicketRequest,
    user: dict = require_perms("helpdesk", [
        "helpdesk.tickets.api.read.own",
        "helpdesk.tickets.api.read.all",
        "helpdesk.tickets.api.read.subtree",
    ]),
    db: DbSession = None,
):
    from itcj2.apps.helpdesk.services import ticket_service

    user_id = int(user["sub"])
    user_dept_code = _get_user_dept_code(db, user_id)
    is_admin = _is_helpdesk_admin(db, user)

    ticket = ticket_service.cancel_ticket(
        db,
        ticket_id=ticket_id,
        user_id=user_id,
        reason=body.reason,
        user_dept_code=user_dept_code,
        is_admin=is_admin,
    )

    logger.info(f"Ticket {ticket.ticket_number} cancelado por usuario {user_id} (dept={user_dept_code}, admin={is_admin})")

    from itcj2.apps.helpdesk.services.notification_helper import HelpdeskNotificationHelper
    try:
        canceled_by_comp_center = (
            (user_dept_code == 'comp_center' or is_admin) and ticket.requester_id != user_id
        )
        HelpdeskNotificationHelper.notify_ticket_canceled(db, ticket)
        if canceled_by_comp_center:
            HelpdeskNotificationHelper.notify_ticket_canceled_by_comp_center(db, ticket)
        db.commit()
    except Exception as notif_error:
        logger.error(f"Error al enviar notificación de ticket cancelado: {notif_error}")

    try:
        from itcj2.sockets.helpdesk import broadcast_ticket_status_changed
        assignee_id = ticket.assigned_to_user_id if hasattr(ticket, "assigned_to_user_id") else None
        await broadcast_ticket_status_changed(
            ticket.id, assignee_id, ticket.area,
            {
                "ticket_id": ticket.id,
                "ticket_number": ticket.ticket_number,
                "old_status": ticket.status,
                "new_status": "CANCELED",
                "area": ticket.area,
            },
            department_id=ticket.requester_department_id,
            actor_id=user_id,
        )
    except Exception as ws_err:
        logger.warning(f"WS broadcast ticket_status_changed (cancel) error: {ws_err}")

    return {"message": "Ticket cancelado exitosamente", "ticket": ticket.to_dict()}


# ==================== EDITAR TICKET PENDIENTE ====================
@router.patch("/{ticket_id}")
def update_ticket(
    ticket_id: int,
    body: UpdateTicketRequest,
    user: dict = require_perms("helpdesk", [
        "helpdesk.tickets.api.read.own",
        "helpdesk.tickets.api.read.all",
        "helpdesk.tickets.api.read.subtree",
    ]),
    db: DbSession = None,
):
    from itcj2.apps.helpdesk.services import ticket_service
    from itcj2.core.services.authz_service import user_roles_in_app, _get_users_with_position

    user_id = int(user["sub"])
    user_roles = user_roles_in_app(db, user_id, "helpdesk")
    secretary_comp_center = _get_users_with_position(db, ["secretary_comp_center"])

    if "admin" not in user_roles and user_id not in secretary_comp_center:
        raise HTTPException(403, detail={"error": "forbidden", "message": "No tienes permiso para editar tickets"})

    ticket = ticket_service.update_pending_ticket(
        db,
        ticket_id=ticket_id,
        updated_by_id=user_id,
        area=body.area,
        category_id=body.category_id,
        priority=body.priority,
        title=body.title,
        description=body.description,
        location=body.location,
    )

    logger.info(f"Ticket {ticket.ticket_number} editado por usuario {user_id}")
    return {"message": "Ticket actualizado exitosamente", "ticket": ticket.to_dict(include_relations=True)}


# ==================== PARTIR TICKET ====================
@router.post("/{ticket_id}/split", status_code=201)
async def split_ticket(
    ticket_id: int,
    body: SplitTicketRequest,
    user: dict = require_perms("helpdesk", [
        "helpdesk.tickets.api.split.all",
        "helpdesk.tickets.api.split.own",
    ]),
    db: DbSession = None,
):
    from itcj2.apps.helpdesk.services import ticket_service, ticket_split_service

    user_id = int(user["sub"])

    # El permiso abre la OPERACIÓN, no el ticket. Desde la fase 2 tiene dos
    # alcances (spec §2-bis, D16):
    #   - .split.all → como en la fase 1: basta con poder VER el ticket
    #     (`can_user_view_ticket`, mismo chequeo que `GET /tickets/{id}`). Sin
    #     esto quien reciba `.split.all` (hoy rol admin y secretary_comp_center;
    #     mañana, lo natural, un jefe de departamento) podría partir CUALQUIER
    #     ticket del instituto adivinando el id.
    #   - .split.own → el técnico solo puede partir el ticket que trae entre
    #     manos: el suyo, o uno sin asignar en la cola de su equipo. "Los
    #     técnicos ven todo el instituto" (`can_user_view_ticket`) NO basta
    #     aquí a propósito (D17): sin esta regla el permiso sería barra libre.
    # El atajo de admin global es obligatorio: ni `can_user_view_ticket` ni la
    # regla de abajo leen el claim `role` del JWT (leen roles/permisos de BD),
    # así que un admin "solo JWT" (token emitido por otra vía) se llevaría un
    # 403 sin este bypass explícito.
    if not is_global_admin(user):
        from itcj2.apps.helpdesk.models.ticket import Ticket as TicketModel
        from itcj2.apps.helpdesk.utils.teams import tech_team_for_user
        from itcj2.core.services.authz_cache import cached_perms

        perms = cached_perms(db, user_id, "helpdesk")
        if "helpdesk.tickets.api.split.all" in perms:
            ticket_service.get_ticket_by_id(db, ticket_id, user_id, check_permissions=True)
        else:
            # Solo .split.own (garantizado por `require_perms`: si no es
            # .all, es .own). 404 antes que 403: primero existencia.
            ticket = db.get(TicketModel, ticket_id)
            if not ticket:
                raise HTTPException(status_code=404, detail="Ticket no encontrado")

            # El equipo del actor sale de sus ROLES en helpdesk, no del JWT
            # — mapeo compartido (`utils/teams.py`), el mismo que usan la
            # pestaña "Equipo" del dashboard y las páginas de detalle (que se
            # lo pasan al cliente para no ofrecer el botón y luego 403).
            team = tech_team_for_user(db, user_id)

            is_own = ticket.assigned_to_user_id == user_id
            is_team_queue = (
                team is not None
                and ticket.assigned_to_user_id is None
                and ticket.assigned_to_team == team
            )
            if not (is_own or is_team_queue):
                raise HTTPException(
                    status_code=403,
                    detail="Solo puedes partir tickets asignados a ti o en la cola de tu equipo",
                )

    original, new_tickets = ticket_split_service.split_ticket(
        db,
        ticket_id=ticket_id,
        split_by_id=user_id,
        original=body.original.model_dump(),
        parts=[p.model_dump() for p in body.parts],
    )

    logger.info(
        f"Ticket {original.ticket_number} partido por usuario {user_id} en "
        f"{1 + len(new_tickets)} tickets"
    )

    from itcj2.apps.helpdesk.services.notification_helper import HelpdeskNotificationHelper
    try:
        HelpdeskNotificationHelper.notify_ticket_split(db, original, new_tickets, user_id)
        db.commit()
    except Exception as notif_error:
        logger.error(f"Error al enviar notificación de ticket partido: {notif_error}")
        # La división ya la comiteó el servicio (commit previo, exitoso): un
        # fallo aquí es solo del aviso. Sin este rollback la sesión queda con
        # la transacción abortada y el to_dict() de más abajo (dispara SELECT
        # de relaciones lazy='dynamic', p. ej. collaborators) truena con
        # PendingRollbackError sin nadie que lo atrape -> 500 para un split
        # que ya estaba comiteado.
        try:
            db.rollback()
        except Exception as rollback_error:
            logger.error(f"Error al hacer rollback tras fallo de notificación: {rollback_error}")

    # Un try POR PARTE: con uno solo alrededor del ciclo, un tropiezo de Redis en
    # la primera parte se saltaba en silencio el anuncio de todas las demás.
    # El import va DENTRO del try (igual que en el resto del archivo) para que
    # nada de este bloque pueda tumbar una división ya comiteada.
    for part in new_tickets:
        try:
            from itcj2.sockets.helpdesk import broadcast_ticket_created
            await broadcast_ticket_created({
                "id": part.id,
                "ticket_number": part.ticket_number,
                "title": part.title,
                "area": part.area,
                "priority": part.priority,
                "status": part.status,
                "requester": part.requester.full_name if part.requester else "Desconocido",
                "department_id": part.requester_department_id,
                "split_from": original.ticket_number,
            }, actor_id=user_id)
        except Exception as ws_err:
            logger.warning(
                f"WS broadcast ticket_created (split) error para {part.ticket_number}: {ws_err}"
            )

    return {
        "success": True,
        "message": f"Ticket {original.ticket_number} dividido en {1 + len(new_tickets)} tickets",
        "data": {
            "original": original.to_dict(include_relations=True),
            "tickets": [t.to_dict(include_relations=True) for t in new_tickets],
        },
    }
