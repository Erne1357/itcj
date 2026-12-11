"""Bandeja de comentarios sin leer del técnico.

Se alimenta de los `core_notifications` tipo TICKET_COMMENT que ya crea
`HelpdeskNotificationHelper.notify_comment_added`: no hay tabla nueva.
"""
from datetime import datetime

from sqlalchemy import Integer, case, cast, func, select, update
from sqlalchemy.orm import Session

from itcj2.apps.helpdesk.models.comment import Comment
from itcj2.apps.helpdesk.models.ticket import Ticket
from itcj2.core.models.notification import Notification
from itcj2.core.models.user import User

# Estados en que el técnico sigue pendiente del ticket (CLOSED/CANCELED/PENDING quedan fuera).
INBOX_STATUSES = ("ASSIGNED", "IN_PROGRESS", "RESOLVED_SUCCESS", "RESOLVED_FAILED")

# El CASE evita que el cast se evalúe sobre un `comment_id` que no sea numérico.
_COMMENT_ID = case(
    (Notification.data["comment_id"].astext.op("~")(r"^\d+$"),
     cast(Notification.data["comment_id"].astext, Integer)),
)


def _scope(user_id: int) -> list:
    """Filtros de la bandeja: avisos sin leer de comentarios en MIS tickets del alcance.
    Se usan con joins a Comment (inner: el comentario borrado no cuenta) y Ticket."""
    return [
        Notification.user_id == user_id,
        Notification.app_name == "helpdesk",
        Notification.type == "TICKET_COMMENT",
        Notification.is_read.is_(False),
        Ticket.assigned_to_user_id == user_id,
        Ticket.status.in_(INBOX_STATUSES),
    ]


def _joined(stmt):
    return (stmt.select_from(Notification)
            .join(Comment, Comment.id == _COMMENT_ID)
            .join(Ticket, Ticket.id == Comment.ticket_id))


class CommentInboxService:
    @staticmethod
    def inbox(db: Session, user_id: int) -> dict:
        """`{"rows": [...], "total": n}`, más reciente primero. 2 sentencias."""
        agg = _joined(select(
            Ticket.id, Ticket.ticket_number, Ticket.title, Ticket.status,
            func.count(Notification.id).label("unread"),
            func.max(Comment.created_at).label("last_at"),
        )).where(*_scope(user_id)).group_by(Ticket.id).order_by(func.max(Comment.created_at).desc())
        rows = db.execute(agg).all()
        if not rows:
            return {"rows": [], "total": 0}

        ranked = _joined(select(
            Comment.ticket_id, Comment.id, Comment.content, Comment.is_internal, Comment.created_at,
            Comment.author_id,
            func.row_number().over(
                partition_by=Comment.ticket_id,
                order_by=(Comment.created_at.desc(), Comment.id.desc())).label("rn"),
        )).where(*_scope(user_id)).subquery()
        last = (select(ranked.c.ticket_id, ranked.c.id, ranked.c.content, ranked.c.is_internal,
                       ranked.c.created_at, User.full_name.label("author_name"))
                .outerjoin(User, User.id == ranked.c.author_id).where(ranked.c.rn == 1))
        last_by_ticket = {r.ticket_id: r for r in db.execute(last)}

        out = []
        for r in rows:
            lc = last_by_ticket.get(r.id)
            if lc is None:  # carrera entre las 2 sentencias: ya se leyó/cerró/reasignó
                continue
            out.append({
                "ticket_id": r.id, "ticket_number": r.ticket_number, "title": r.title,
                "status": r.status, "unread": r.unread,
                "last_comment": {"id": lc.id, "content": lc.content, "is_internal": lc.is_internal,
                                 "created_at": lc.created_at, "author_name": lc.author_name},
            })
        return {"rows": out, "total": sum(r["unread"] for r in out)}

    @staticmethod
    def unread_map(inbox: dict) -> dict[int, int]:
        return {r["ticket_id"]: r["unread"] for r in inbox["rows"]}

    @staticmethod
    def mark_read(db: Session, user_id: int, ticket_id: int | None = None) -> int:
        """Marca leídos mis avisos de comentario. Con `ticket_id`: solo ese ticket, sin
        filtro de asignación ni estado (abrir el ticket siempre limpia). Sin él: el
        alcance de la bandeja. Hace commit."""
        if ticket_id is not None:
            cond = [Notification.user_id == user_id, Notification.app_name == "helpdesk",
                    Notification.type == "TICKET_COMMENT", Notification.is_read.is_(False),
                    Notification.ticket_id == ticket_id]
        else:
            ids = _joined(select(Notification.id)).where(*_scope(user_id))
            cond = [Notification.id.in_(ids)]
        count = db.execute(
            update(Notification).where(*cond).values(is_read=True, read_at=datetime.now()),
            execution_options={"synchronize_session": False},
        ).rowcount
        db.commit()
        return count
