"""Lógica de documentos del proceso de titulación."""
from __future__ import annotations

import logging

from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)


class DocumentVersionChanged(ValueError):
    """`review(..., expected_version=N)` encontró OTRA versión del documento:
    el alumno cambió el archivo entre que el personal lo vio y lo aprobó
    (Ruling R10 de la revisión final del reemplazo en cotejo, 2026-10-15).
    Subclase de `ValueError` para que cualquier `except ValueError` existente
    la siga atrapando; la ruta del panel de Citas la distingue para contestar
    200 + aviso en vez de 400."""


class DocumentService:
    # Fase 1 por PERFIL (spec 2026-09-30-titulatec-posgrado-design.md §4.4,
    # invariante 1: el set de fase 1 de un proceso sale SOLO de aquí). Retira
    # al antiguo `INITIAL_DOC_TYPES` -- el mismo literal de 3 códigos repetido
    # aquí y en `pages/{documents,student,appointments,admin}.py`, sin
    # distinguir perfil; esas páginas siguen con su copia hasta que las
    # Tareas 4 y 5 las hagan consumir este servicio.
    #
    # `BASE_INITIAL_DOCS`: acta, certificado y CURP -- licenciatura Y el
    # "suelo" de posgrado. `POSGRADO_EXTRA_DOCS`: los 4 que solo sube un
    # egresado de posgrado (`TrackService.TRACK_POSGRADO`) -- cédula
    # profesional, título, oficios de autorización de la DEPI y el
    # comprobante de e.firma/cita SAT. Ver `initial_doc_types`.
    BASE_INITIAL_DOCS: tuple[str, ...] = ("birth_certificate", "high_school_cert", "curp")
    POSGRADO_EXTRA_DOCS: tuple[str, ...] = (
        "professional_license", "degree_title", "postgrad_authorization", "efirma_sat",
    )

    # Ayuda por espacio (alumno), SOLO los 4 extras -- los 3 base no cambian
    # de texto por perfil (spec §4.4). D6: cédula y título son del GRADO
    # ANTERIOR (maestría los sube de licenciatura; doctorado, de maestría).
    # D5: los oficios de la DEPI van en un solo PDF.
    INITIAL_DOC_HINTS: dict[str, str] = {
        "professional_license": (
            "De tu grado anterior (licenciatura si cursaste maestría; "
            "maestría si cursaste doctorado)."
        ),
        "degree_title": (
            "De tu grado anterior (licenciatura si cursaste maestría; "
            "maestría si cursaste doctorado)."
        ),
        "postgrad_authorization": "Júntalos en un solo PDF.",
        "efirma_sat": "Comprobante de tu e.firma o de tu cita con el SAT.",
    }

    # Sin acentos a propósito: viaja en el header `X-Tt-Error` (latin-1 en
    # Starlette, UTF-8 en su TestClient), igual que los de `PhaseService`.
    PHASE_CLOSED_MSG = ("La fase de este documento ya fue aprobada: su dictamen "
                        "ya no admite rechazo ni cambios.")

    # Reemplazo en la cita de cotejo (spec 2026-10-15-titulatec-reemplazo-
    # cotejo-design.md §4.1): los `ValueError` de `request_replacement`. Mismo
    # ASCII que `PHASE_CLOSED_MSG`, por la misma razón (viajan en `X-Tt-Error`).
    REPLACEMENT_NOTE_MAX = 1000
    REPLACEMENT_NOTE_REQUIRED_MSG = "Escribe el motivo del reemplazo."
    REPLACEMENT_NOTE_TOO_LONG_MSG = "El motivo del reemplazo admite hasta 1000 caracteres."
    REPLACEMENT_NO_PROCESS_MSG = "El proceso no existe."
    REPLACEMENT_INACTIVE_MSG = ("El proceso no esta activo: no admite reemplazo "
                                "de documentos.")
    # 2026-11-10: ya no solo en el cotejo -- en cualquier fase tras la 01.
    REPLACEMENT_PHASE1_OPEN_MSG = ("La fase 01 sigue abierta: el documento se corrige "
                                   "con el dictamen de la bandeja de Documentos.")
    REPLACEMENT_NOT_INITIAL_MSG = ("Ese documento no es de la fase 01 del alumno: "
                                   "no admite reemplazo.")
    REPLACEMENT_NO_DOC_MSG = ("El alumno no ha subido ese documento: no hay nada "
                              "que reemplazar.")
    # R8 (revisión final): `save()` de un tipo de una fase YA PASADA sin
    # reemplazo abierto -- p. ej. la subida en vuelo que llega después de que
    # la jefa aprobó el reemplazo.
    REPLACEMENT_CLOSED_MSG = ("El reemplazo de este documento ya se cerro: ya no "
                              "admite cambios.")
    # R10: `review(..., expected_version=)` con otra versión en la fila. La ruta
    # del panel muestra su propio texto acentuado; este es el del `ValueError`.
    REPLACEMENT_VERSION_CHANGED_MSG = ("El alumno cambio el archivo: revisalo antes "
                                       "de aprobar.")
    # Subida por la jefa de SE (spec 2026-12-03-titulatec-subida-por-jefa): los
    # `ValueError` de `upload_on_behalf`, ASCII por lo mismo. «No existe» reusa
    # `REPLACEMENT_NO_PROCESS_MSG`.
    UPLOAD_ONBEHALF_INACTIVE_MSG = ("El proceso no esta activo: no admite subir "
                                    "documentos.")
    UPLOAD_ONBEHALF_NOT_INITIAL_MSG = "Ese documento no es de la fase 01 del alumno."
    UPLOAD_ONBEHALF_KIND_MSG = "El archivo no corresponde al tipo de documento."

    # ------------------------------------------------------------- set por perfil
    @staticmethod
    def initial_doc_types(track: str) -> tuple[str, ...]:
        """Documentos de la fase 1 para un PERFIL ya resuelto (no un proceso).

        `track` es lo que devuelve `TrackService` (invariante 2: el perfil
        sale SOLO de ahí, nadie más compara nombres de carrera ni `level`).
        Posgrado (`TrackService.TRACK_POSGRADO`): los 3 base + los 4 extras,
        EN ESE ORDEN -- el orden importa para `initial_docs_summary` y para
        la UI que itera esta tupla (los base van primero, igual que hoy).
        Cualquier otro valor -- incluido uno que no debería llegar tras pasar
        por `TrackService` -- cae a licenciatura: falla CERRADO (pide de más,
        nunca de menos).
        """
        from itcj2.apps.titulatec.services.track_service import TRACK_POSGRADO

        if track == TRACK_POSGRADO:
            return DocumentService.BASE_INITIAL_DOCS + DocumentService.POSGRADO_EXTRA_DOCS
        return DocumentService.BASE_INITIAL_DOCS

    @staticmethod
    def initial_doc_types_for(db: Session, process) -> tuple[str, ...]:
        """`initial_doc_types` del perfil de un proceso YA CARGADO."""
        from itcj2.apps.titulatec.services.track_service import TrackService

        return DocumentService.initial_doc_types(TrackService.for_process(db, process))

    @staticmethod
    def initial_doc_types_for_id(db: Session, process_id: int) -> tuple[str, ...]:
        """Igual que `initial_doc_types_for`, buscando primero el proceso por id.

        Un proceso inexistente resuelve a licenciatura, igual que
        `TrackService.for_process_id` -- nunca una excepción.
        """
        from itcj2.apps.titulatec.services.track_service import TrackService

        return DocumentService.initial_doc_types(TrackService.for_process_id(db, process_id))

    @staticmethod
    def initial_doc_types_by_process(db: Session, processes) -> dict[int, tuple[str, ...]]:
        """`initial_doc_types_for` de VARIOS procesos en UNA sola consulta.

        Para bandejas y barridos que ya trajeron la lista completa de
        procesos (p. ej. `AppointmentService.queue_candidates`,
        `MailReminders._documentos`): resolver el perfil proceso por proceso
        dispararía la consulta de `TrackService.for_process` (carrera) una
        vez por candidato. Vía `TrackService.for_processes` -- lista vacía o
        sin ningún `program_id` no consulta nada.
        """
        from itcj2.apps.titulatec.services.track_service import TrackService

        tracks = TrackService.for_processes(db, processes)
        return {pid: DocumentService.initial_doc_types(track) for pid, track in tracks.items()}

    # ----------------------------------------------------------------- bitacora
    @staticmethod
    def _log(db: Session, process_id: int, actor_id: int | None, event_type: str,
             phase_number: int | None, payload: dict | None = None) -> None:
        """Escribe un `ProcessEvent`. Gemelo del de `appointment_service`.

        **No commitea**: se llama dentro de los metodos que ya son duenos de su
        transaccion, justo antes de su `commit()`.

        Existe porque de un documento no quedaba ABSOLUTAMENTE NADA de lo
        anterior: `save()` pisa la fila y `storage.save_document` pisa el archivo
        (nombre fijo `{control}_{ETIQUETA}.{ext}`), y `review()` pisa `review_note`. Un
        acta rechazada por falta de sello y vuelta a subir no dejaba ni el motivo
        ni la fecha ni quien la rechazo.
        """
        from itcj2.apps.titulatec.models import ProcessEvent
        db.add(ProcessEvent(
            process_id=process_id, actor_id=actor_id,
            event_type=event_type, phase_number=phase_number, payload=payload,
        ))

    @staticmethod
    def excused_initial_docs(process, present_codes,
                             *, initial_docs_phase: int | None) -> "frozenset[str]":
        """ÚNICO predicado que decide la dispensa R-G (Ruling R11, revisión final
        2026-09-30: R-G se quedaba en la elegibilidad -- `initial_docs_all_approved`
        ya la aplicaba -- pero los CONTADORES seguían contando los 4 extras
        dispensados como pendientes: la bandeja de Documentos, el resumen del
        alumno, el visor de cotejo y el expediente tenían cada uno su propia
        copia, o ninguna, de esta misma cuenta).

        Devuelve los códigos de `POSGRADO_EXTRA_DOCS` que se DISPENSAN para
        `process`: los que NO están en `present_codes` (sin fila `Document`)
        **y** cuyo proceso ya pasó la fase de `initial_docs` -- `current_phase`
        mayor que `initial_docs_phase` (el número de esa fase en el catálogo,
        `PhaseService.phase_number_for_code(db, "initial_docs")`). Sin catálogo
        (`initial_docs_phase=None`), sin proceso, o con la fase 1 todavía
        abierta o en curso (`current_phase <= initial_docs_phase`): nada se
        dispensa -- falla CERRADO, misma política que el resto de esta guarda.

        Un extra que SÍ tiene fila (está en `present_codes`) NUNCA aparece
        aquí, sea cual sea su estado (`approved`/`rejected`/`pending`): se
        evalúa como cualquier otro documento, nunca se dispensa por el simple
        hecho de tener fila. Los 3 `BASE_INITIAL_DOCS` nunca entran aquí (no
        forman parte de `POSGRADO_EXTRA_DOCS`): se exigen siempre, haya
        pasado la fase o no.

        PREDICADO PURO a propósito -- sin `db`, sin consultas: el LLAMADOR
        resuelve `initial_docs_phase` UNA SOLA VEZ (`PhaseService.
        phase_number_for_code`) y lo reparte a cada proceso, para que un lote
        de N filas (`pages/documents.py::_doc_rows`) no pague una consulta al
        catálogo de fases POR FILA -- volvería a ser el N+1 que ya se cerró
        ahí (ver su docstring).
        """
        if process is None or initial_docs_phase is None:
            return frozenset()
        current = process.current_phase
        if not isinstance(current, int) or current <= initial_docs_phase:
            return frozenset()
        return frozenset(
            code for code in DocumentService.POSGRADO_EXTRA_DOCS
            if code not in present_codes
        )

    @staticmethod
    def initial_docs_all_approved(db, process_id: int,
                                  codes: tuple[str, ...] | None = None) -> bool:
        """True si todos los documentos iniciales de `codes` están `approved`.

        `codes=None` (uso normal): el set del PROPIO proceso
        (`initial_doc_types_for_id`) -- licenciatura, 3; posgrado, 7. Quien ya
        tiene el set en mano (p. ej. un lote resuelto con
        `initial_doc_types_by_process`) lo pasa explícito para no repetir esa
        consulta por candidato.

        R-G (spec 2026-09-30-titulatec-posgrado-design.md §5, invariante 8,
        deriva de D9; predicado centralizado en `excused_initial_docs`,
        Ruling R11): un proceso de posgrado que YA PASÓ la fase de
        `initial_docs` no se regresa por los extras de posgrado que le
        falten -- esos códigos FALTANTES dejan de contar. Uno que SÍ tiene
        fila debe estar `approved`, igual que cualquier otro; los 3 base
        SIEMPRE se exigen, haya pasado la fase o no. Sin proceso o sin
        catálogo de fases, la fase 1 se trata como ABIERTA (se exige el set
        completo) -- nunca se lanza una excepción por esto.

        El número de fase de `initial_docs` se consulta SOLO si hace falta
        -- un extra ausente --; con `codes` sin extras (licenciatura) esa
        consulta ni se intenta.

        Desde la Tarea 7 (spec 2026-10-04-titulatec-paginacion-design.md §8)
        es un envoltorio de `initial_docs_approved_map` con UN proceso: la
        regla vive en un solo sitio. Un id inexistente se evalúa como un
        proceso sin carrera y sin fase (licenciatura, nada dispensado) --
        igual que antes, nunca una excepción.
        """
        from types import SimpleNamespace

        from itcj2.apps.titulatec.models import TitulationProcess

        proceso = db.get(TitulationProcess, process_id)
        if proceso is None:
            proceso = SimpleNamespace(id=process_id, program_id=None, current_phase=None)
        codes_by_process = {process_id: tuple(codes)} if codes is not None else None
        return DocumentService.initial_docs_approved_map(
            db, [proceso], codes_by_process=codes_by_process)[process_id]

    @staticmethod
    def initial_docs_approved_map(db, processes, *,
                                  codes_by_process: dict | None = None,
                                  replacement_ok: bool = False) -> dict[int, bool]:
        """`initial_docs_all_approved` de VARIOS procesos YA CARGADOS, en
        consultas FIJAS (Tarea 7, spec 2026-10-04-titulatec-paginacion-
        design.md §8): la cola de «Citas de cotejo» la pedía candidato por
        candidato y código por código (N x 3..7 consultas).

        Consultas, sin importar cuántos procesos: el perfil
        (`initial_doc_types_by_process`, a lo sumo una -- se omite para los
        que lleguen en `codes_by_process`), los documentos del set en juego
        (una, `IN` de procesos y de códigos) y el número de fase de
        `initial_docs` (una, y SOLO si algún posgrado tiene un extra sin fila
        -- igual que antes).

        MISMA regla que siempre: todos los códigos del set del proceso
        `approved`; un extra de `POSGRADO_EXTRA_DOCS` SIN fila se dispensa si
        `excused_initial_docs` lo dice (R-G, fase 1 ya cerrada); uno CON fila
        se evalúa como cualquier otro; los 3 base se exigen siempre.

        `codes_by_process` (opcional): {process_id: codes} ya resuelto por
        el llamador; un proceso que no aparezca ahí cae a su propio perfil.
        Lista vacía -> `{}` sin consultar.

        `replacement_ok` (2026-10-15, spec titulatec-reemplazo-cotejo §4.5):
        un documento con REEMPLAZO ABIERTO (`replacement_open`, R7: bandera y
        no `approved`; pedido en la cita de cotejo) cuenta como aprobado. Lo pide SOLO
        la cola del encargado (`AppointmentService.queue_candidates`: agendar
        no se atrasa por un reemplazo, D2). Por omisión `False`: la regla
        estricta de siempre, la del auto-avance 1->2 de la bandeja. Las
        mismas consultas en los dos modos (la columna viaja en la consulta de
        estados de siempre).
        """
        from itcj2.apps.titulatec.models import Document
        from itcj2.apps.titulatec.services.phase_service import PhaseService

        processes = [p for p in processes if p is not None]
        if not processes:
            return {}
        codes_by_process = dict(codes_by_process or {})
        sin_set = [p for p in processes if p.id not in codes_by_process]
        if sin_set:
            codes_by_process.update(DocumentService.initial_doc_types_by_process(db, sin_set))

        en_juego = set()
        for p in processes:
            en_juego.update(codes_by_process[p.id])
        # (proceso, tipo) -> (review_status, ¿reemplazo abierto?)
        estados: dict[tuple[int, str], tuple[str, bool]] = {}
        if en_juego:
            estados = {
                (pid, code): (status, DocumentService.replacement_open(status, abierto_en))
                for pid, code, status, abierto_en in
                db.query(Document.process_id, Document.type_code, Document.review_status,
                         Document.replacement_requested_at)
                .filter(Document.process_id.in_({p.id for p in processes}),
                        Document.type_code.in_(en_juego))
                .all()
            }

        sin_calcular = object()
        fase_initial = sin_calcular
        salida: dict[int, bool] = {}
        for p in processes:
            ok = True
            excused = None
            for code in codes_by_process[p.id]:
                fila = estados.get((p.id, code))
                status = fila[0] if fila is not None else None
                if replacement_ok and fila is not None and fila[1]:
                    continue
                if status is None and code in DocumentService.POSGRADO_EXTRA_DOCS:
                    if excused is None:
                        if fase_initial is sin_calcular:
                            fase_initial = PhaseService.phase_number_for_code(
                                db, "initial_docs")
                        # `present_codes` vacío: el predicado solo necesita
                        # saber que ESTE código no tiene fila.
                        excused = DocumentService.excused_initial_docs(
                            p, frozenset(), initial_docs_phase=fase_initial)
                    if code in excused:
                        continue
                    ok = False
                    break
                if status != "approved":
                    ok = False
                    break
            salida[p.id] = ok
        return salida

    @staticmethod
    def initial_docs_summary(db, process_id: int,
                             codes: tuple[str, ...] | None = None,
                             *, process=None) -> dict:
        """Resumen de los documentos iniciales del proceso en pocas consultas FIJAS.

        Lo consume el acordeón del dashboard del alumno, la pantalla más
        visitada de la app: `initial_docs_all_approved` haría una consulta
        por código (y no distingue rechazado de faltante), así que ahí sería
        un N+1. `codes=None` (uso normal) resuelve el set del PROPIO proceso
        (`initial_doc_types_for_id`); quien ya lo tenga en mano lo pasa
        explícito. Las consultas de documentos y nombres son SIEMPRE dos
        (más, a lo sumo, UNA de `TitulationProcess` y otra de
        `PhaseDefinition` -- ver R-G abajo -- SOLO cuando hace falta), sin
        importar cuántos códigos traiga `codes` -- solo cambia el `IN (...)`.

        `status` por documento: ``approved|rejected|pending|missing|excused``.
        ``missing`` es el pseudo-estado de la UI cuando no hay fila (mismo
        criterio que `pages/documents.py:31`), no un valor de
        `Document.review_status`.

        R-G (spec 2026-09-30-titulatec-posgrado-design.md §5, invariante 8;
        Ruling R11): un extra de `POSGRADO_EXTRA_DOCS` sin fila, dispensado
        por `excused_initial_docs` (fase 1 ya cerrada), sale con
        ``status="excused"`` -- OTRO pseudo-estado de la UI, «se entrega en
        el cotejo», nunca un valor de `Document.review_status`. `total` y
        `uploaded` cuentan SOLO lo exigible EN LÍNEA -- se excluyen los
        dispensados -- así que para licenciatura y para un posgrado que
        sigue en fase 1 el resultado es IDÉNTICO al de hoy (ahí nunca hay
        dispensados). El número de fase de `initial_docs` (y el `process`, si
        no llega ya resuelto) se calculan LA PRIMERA VEZ que hace falta --
        algún extra sin fila -- igual que en `initial_docs_all_approved`;
        `process` (opcional): el llamador que YA cargó el `TitulationProcess`
        (p. ej. `pages/student.py`) lo pasa para no repetir ese `db.get`.
        """
        from itcj2.apps.titulatec.models import Document, DocumentType, TitulationProcess
        from itcj2.apps.titulatec.services.phase_service import PhaseService

        if codes is None:
            codes = DocumentService.initial_doc_types_for_id(db, process_id)

        docs = {
            d.type_code: d for d in
            db.query(Document)
            .filter(Document.process_id == process_id, Document.type_code.in_(codes))
            .all()
        }
        # Sin `is_active`: si un tipo se desactiva, el documento ya subido debe
        # seguir mostrándose con su nombre, no con el código crudo.
        names = {
            t.code: t.name for t in
            db.query(DocumentType).filter(DocumentType.code.in_(codes)).all()
        }

        present_codes = frozenset(docs.keys())
        excused = frozenset()
        if any(code in DocumentService.POSGRADO_EXTRA_DOCS and code not in present_codes
               for code in codes):
            if process is None:
                process = db.get(TitulationProcess, process_id)
            n = PhaseService.phase_number_for_code(db, "initial_docs")
            excused = DocumentService.excused_initial_docs(
                process, present_codes, initial_docs_phase=n)

        items, counts = [], {"approved": 0, "rejected": 0, "pending": 0, "missing": 0,
                             "excused": 0}
        for code in codes:
            doc = docs.get(code)
            if doc is None and code in excused:
                status = "excused"
            else:
                status = doc.review_status if doc else "missing"
            if status not in counts:          # valor inesperado en BD: no lo perdemos
                counts[status] = 0
            counts[status] += 1
            items.append({
                "code": code,
                "name": names.get(code, code),
                "status": status,
                "note": (doc.review_note if doc else None),
            })
        total = len(codes) - counts["excused"]
        return {
            "total": total,
            "uploaded": total - counts["missing"],
            "counts": counts,
            "items": items,
        }

    @staticmethod
    def sync_initial_phase(db: Session, process) -> str | None:
        """Sincroniza `ProcessPhase(1)` según cuántos documentos iniciales DEL
        PERFIL del proceso (`initial_doc_types_for`: licenciatura, 3;
        posgrado, 7) están presentes. Reemplaza al antiguo
        `POST /student/phase/1/submit` (Tarea 1, 2026-09-28, plan
        titulatec-correos-notificaciones): la fase 1 ya no se "envía" a mano,
        se sincroniza sola en cada `save()`/`delete()` de un documento de esa
        fase.

        Contrato (falla CERRADO, misma política que el resto de esta guarda):

        - El número de fase sale del catálogo
          (`PhaseService.phase_number_for_code(db, "initial_docs")`). Sin
          catálogo, no toca nada.
        - Solo actúa si `process.status == "active"` **y**
          `process.current_phase` es justo esa fase: una fase ya pasada,
          todavía futura, o un proceso en pausa/cerrado no se tocan.
        - TODOS presentes -> `"in_review"`, pero SOLO si estaba en
          `pending|in_progress|rejected` (crea la fila `ProcessPhase` si
          falta, como hacía la ruta vieja).
        - Falta alguno -> `"in_progress"`, pero SOLO si estaba `"in_review"`.
        - NUNCA toca `approved` ni `skipped` (R-G, spec §5: `init-posgrado` y
          esta misma función re-sincronizando una fase ya cerrada no pueden
          regresarla).

        Esto NO es una guarda de acceso (no lanza `ValueError`): es un efecto
        secundario de guardar/borrar un documento, así que ante cualquier caso
        fuera de su alcance simplemente no hace nada.

        Devuelve el estado nuevo ESCRITO, o `None` si no tocó nada. **No hace
        commit ni flush propio** -- quien la llama (`save`/`delete`) ya tiene
        su propia transacción abierta y decide cuándo confirmar; si el
        llamador acaba de borrar una fila, tiene que `flush()` ANTES de llamar
        aquí (ver `delete()`) para que la cuenta de abajo no incluya lo que se
        está borrando.
        """
        from itcj2.apps.titulatec.models import Document, ProcessPhase
        from itcj2.apps.titulatec.services.phase_service import PhaseService

        n = PhaseService.phase_number_for_code(db, "initial_docs")
        if n is None:
            return None
        if process.status != "active" or process.current_phase != n:
            return None

        codes = DocumentService.initial_doc_types_for(db, process)
        count = (
            db.query(Document)
            .filter(Document.process_id == process.id,
                    Document.type_code.in_(codes))
            .count()
        )
        complete = count >= len(codes)

        phase = db.query(ProcessPhase).filter_by(process_id=process.id, phase_number=n).first()
        current_status = phase.status if phase else "pending"

        if complete:
            if current_status not in ("pending", "in_progress", "rejected"):
                return None
            new_status = "in_review"
        else:
            if current_status != "in_review":
                return None
            new_status = "in_progress"

        if not phase:
            phase = ProcessPhase(process_id=process.id, phase_number=n)
            db.add(phase)
        phase.status = new_status
        return new_status

    @staticmethod
    def last_uploads(db: Session, process_ids: list[int],
                     codes: list[str] | None = None) -> dict:
        """Ultima llegada de cada (proceso, tipo) segun la bitacora, en UN lote.

        Extraido de `pages/documents.py::_last_uploads` (Tarea 2, 2026-09-28,
        plan titulatec-correos-notificaciones): la bandeja del personal (FIFO
        de "Por evaluar") y la vista del alumno (`pages/student.py::
        _docs_status_ctx`, linea "Enviado el ...") necesitan la MISMA fuente de
        verdad de "cuando llego de verdad cada documento" -- `Document` no
        sirve sola porque una resubida NO resetea `created_at`
        (`DocumentService.save` actualiza la fila en su lugar, solo sube
        `version`) y `updated_at` no tiene `onupdate` ni la escribe nadie. Cada
        subida real SI deja un `ProcessEvent(document_uploaded)` en la MISMA
        transaccion (ver `save()` arriba), con `type_code` en el payload. Se
        toma el MAXIMO por (proceso, tipo): un documento rechazado y vuelto a
        subir cuenta desde la resubida, no desde el primer intento -- es una
        llegada NUEVA.

        `codes` (opcional): filtra el TIPO ademas del proceso -- la vista del
        alumno solo necesita uno a la vez; `None` (por omision) considera
        cualquier tipo, el comportamiento de siempre para la bandeja
        (`pages/documents.py::_last_uploads`, que delega aqui y no lo pasa).
        Filtra DESPUES de traer las filas (no en SQL): mismo numero y forma de
        consulta que antes, asi que `_order_pending_by_wait` sigue costando
        UNA consulta por lote (`test_documents_fifo.py::
        test_la_pestana_pendiente_no_escala_con_las_filas`).
        """
        from itcj2.apps.titulatec.models import ProcessEvent

        if not process_ids:
            return {}
        ultimas = {}
        filas = (db.query(ProcessEvent.process_id, ProcessEvent.payload, ProcessEvent.created_at)
                 .filter(ProcessEvent.process_id.in_(process_ids),
                         ProcessEvent.event_type == "document_uploaded")
                 .all())
        for process_id, payload, subido_en in filas:
            type_code = (payload or {}).get("type_code")
            if not type_code or (codes is not None and type_code not in codes):
                continue
            clave = (process_id, type_code)
            if clave not in ultimas or subido_en > ultimas[clave]:
                ultimas[clave] = subido_en
        return ultimas

    @staticmethod
    def get_active_process(db: Session, student_id: int):
        """Proceso activo más reciente del alumno (o None)."""
        from itcj2.apps.titulatec.models import TitulationProcess
        return (
            db.query(TitulationProcess)
            .filter_by(student_id=student_id)
            .order_by(TitulationProcess.created_at.desc())
            .first()
        )

    @staticmethod
    def _storage_keys(db: Session, process) -> tuple[str, str]:
        """Devuelve (period_code, control_number) para las rutas de archivo."""
        from itcj2.core.models.user import User
        period_code = process.cohort.period_code if process.cohort else "sin_periodo"
        student = db.get(User, process.student_id)
        control = (student.control_number if student else None) or str(process.student_id)
        return str(period_code), str(control)

    @staticmethod
    def get_document(db: Session, process_id: int, type_code: str):
        from itcj2.apps.titulatec.models import Document
        return (
            db.query(Document)
            .filter_by(process_id=process_id, type_code=type_code)
            .first()
        )

    @staticmethod
    def _locked_document(db: Session, process_id: int, type_code: str):
        """La fila del documento BLOQUEADA (`SELECT ... FOR UPDATE`) y releída
        tras el bloqueo (`populate_existing`: si el objeto ya estaba en la
        sesión, sus atributos se pisan con lo que hay en BD AHORA, no con lo
        que se leyó antes de esperar el lock). O None.

        Ruling R8 (revisión final 2026-10-15): la usan `save()`, `review()` y
        `request_replacement`, así que dos escrituras sobre el mismo
        documento se SERIALIZAN -- una subida en vuelo y la aprobación del
        reemplazo ya no se pisan: la segunda en llegar ve lo que dejó la
        primera.
        """
        from itcj2.apps.titulatec.models import Document
        return (
            db.query(Document)
            .filter_by(process_id=process_id, type_code=type_code)
            .with_for_update()
            .populate_existing()
            .first()
        )

    @staticmethod
    def list_phase_document_types(db: Session, phase_number: int) -> list:
        from itcj2.apps.titulatec.models import DocumentType
        return (
            db.query(DocumentType)
            .filter_by(phase_number=phase_number, is_active=True)
            .order_by(DocumentType.id)
            .all()
        )

    @staticmethod
    def _next_version(db: Session, process_id: int, type_code: str) -> int:
        """Versión de una fila NUEVA de ese (proceso, tipo) (D7, spec 2026-10-15-
        titulatec-reemplazo-cotejo-design.md §4.6).

        `1 + max(subidas previas, mayor payload.version de esas subidas)`, según
        los `ProcessEvent(document_uploaded)`: la fila se borra con `delete()`,
        pero cada subida real dejó su evento con `type_code` (y `version`) en el
        payload. Sin bitácora -- la primera subida de verdad -- da 1, igual que
        antes. Una versión que no sea entero en el payload se ignora (cuenta
        como subida, no como tope).

        UNA consulta, y solo al crear la fila: filtra el TIPO en Python, igual
        que `last_uploads` (el `payload` es `json`, no `jsonb`). Se llama ANTES
        del `_log` de la subida en curso, así que esa no se cuenta.
        """
        from itcj2.apps.titulatec.models import ProcessEvent

        subidas, tope = 0, 0
        for (payload,) in (db.query(ProcessEvent.payload)
                           .filter(ProcessEvent.process_id == process_id,
                                   ProcessEvent.event_type == "document_uploaded")
                           .all()):
            if not isinstance(payload, dict) or payload.get("type_code") != type_code:
                continue
            subidas += 1
            v = payload.get("version")
            if isinstance(v, int) and not isinstance(v, bool) and v > tope:
                tope = v
        return 1 + max(subidas, tope)

    @staticmethod
    def save(
        db: Session,
        process,
        type_code: str,
        *,
        raw: bytes,
        original_name: str,
        content_type: str | None,
        uploaded_by_id: int,
        prepared=None,
    ):
        """Guarda/sobreescribe el documento de un tipo. Solo última versión.

        `version`: actualizar una fila existente suma 1; crear una (primera
        subida, o tras un `delete()`) continúa la numeración de la bitácora
        (`_next_version`, 2026-10-15). Nunca toca `replacement_requested_at`:
        resubir un reemplazo lo deja «por evaluar» y ABIERTO hasta que se
        apruebe (`review`).

        **La fila se lee BLOQUEADA y ANTES de tocar el disco** (Ruling R8 de
        la revisión final del reemplazo en cotejo, 2026-10-15). Si el TIPO es
        de una fase que el proceso ya pasó (`current_phase > dtype.
        phase_number`), la única subida válida es la de un reemplazo ABIERTO
        (`replacement_open`), y se exige aquí, dentro de esta misma
        transacción y con la fila bloqueada: la guarda de la ruta
        (`student_can_replace`) corre antes, en otra transacción, y entre las
        dos la jefa pudo aprobar el reemplazo. Sin esto la subida en vuelo
        pisaba el archivo y el dictamen ya aprobados (volvía a `pending`) y
        dejaba la fase 2 liberable con un documento sin dictaminar. Cerrado
        -> `ValueError(REPLACEMENT_CLOSED_MSG)` sin escribir nada, tampoco el
        archivo (su nombre es fijo por tipo: escribirlo antes pisaba el
        aprobado). La fase actual y las futuras no cambian.

        ``prepared`` (opcional, revisión 2026-09-28 m1): lo que devolvió
        ``storage.prepare_document`` — validado y comprimido — calculado FUERA
        de cualquier transacción. La ruta del alumno lo pasa así para que la
        conexión no quede «idle in transaction» los segundos que tarda comprimir
        un PDF; entonces aquí solo se escribe el archivo y la fila. Sin él, se
        valida y comprime aquí mismo (``storage.save_document``), como siempre.
        """
        from itcj2.apps.titulatec.models import Document, DocumentType
        from itcj2.apps.titulatec.services.phase_service import PhaseService
        from itcj2.apps.titulatec.utils import storage

        dtype = db.query(DocumentType).filter_by(code=type_code, is_active=True).first()
        if not dtype:
            raise ValueError(f"Tipo de documento desconocido: {type_code}")

        # R8: bloqueo y re-verificación ANTES del disco (ver docstring).
        doc = DocumentService._locked_document(db, process.id, type_code)
        fase_tipo, actual = dtype.phase_number, getattr(process, "current_phase", None)
        if (isinstance(fase_tipo, int) and isinstance(actual, int)
                and not isinstance(actual, bool) and actual > fase_tipo
                and not (doc is not None and DocumentService.replacement_open(
                    doc.review_status, doc.replacement_requested_at))):
            raise ValueError(DocumentService.REPLACEMENT_CLOSED_MSG)

        period_code, control = DocumentService._storage_keys(db, process)
        if prepared is None:
            meta = storage.save_document(
                raw=raw,
                original_name=original_name,
                content_type=content_type,
                period_code=period_code,
                control_number=control,
                type_code=type_code,
                file_kind=dtype.file_kind,
            )
        else:
            # Se preparó con las reglas de OTRO tipo de archivo: no se escribe.
            if prepared.file_kind != dtype.file_kind:
                raise ValueError("El archivo no corresponde al tipo de documento.")
            meta = storage.write_document(
                prepared,
                period_code=period_code,
                control_number=control,
                type_code=type_code,
            )

        if doc:
            doc.file_path = meta["file_path"]
            doc.original_name = meta["original_name"]
            doc.mime_type = meta["mime_type"]
            doc.size_bytes = meta["size_bytes"]
            doc.version = (doc.version or 1) + 1
            # Reenvío = archivo nuevo sin dictaminar: vuelve a «por evaluar» y no
            # arrastra NADA del dictamen anterior, tampoco quién lo dio
            # (2026-10-09: `reviewed_by_id` se quedaba con el revisor viejo).
            doc.review_status = "pending"
            doc.review_note = None
            doc.reviewed_by_id = None
            doc.uploaded_by_id = uploaded_by_id
        else:
            doc = Document(
                process_id=process.id,
                phase_number=dtype.phase_number or 0,
                type_code=type_code,
                file_path=meta["file_path"],
                original_name=meta["original_name"],
                mime_type=meta["mime_type"],
                size_bytes=meta["size_bytes"],
                # D7 (2026-10-15): tras un borrado la fila es NUEVA, pero la
                # numeración sigue la de la bitácora -- antes volvía a 1.
                version=DocumentService._next_version(db, process.id, type_code),
                review_status="pending",
                uploaded_by_id=uploaded_by_id,
            )
            db.add(doc)

        db.flush()
        DocumentService._log(
            db, process.id, uploaded_by_id, "document_uploaded",
            dtype.phase_number,
            {"type_code": type_code, "original_name": doc.original_name,
             "version": doc.version},
        )
        # Tarea 1 (2026-09-28): la fase 1 ya no se "envía" a mano -- se
        # sincroniza sola en cuanto el TIPO subido es uno de los iniciales.
        # Antes de su commit, como el resto de esta transacción.
        if dtype.phase_number == PhaseService.phase_number_for_code(db, "initial_docs"):
            DocumentService.sync_initial_phase(db, process)
        db.commit()
        db.refresh(doc)
        return doc

    @staticmethod
    def review(db: Session, process_id: int, type_code: str, *, status: str, note: str | None,
               reviewer_id: int, expected_version: int | None = None) -> bool:
        """Aprueba o rechaza un documento (status 'approved'|'rejected').

        **Guarda angosta a propósito -- NO es la gemela de
        `FormatBService.review`.** Esa usa `PhaseService.assert_can_transition`,
        que exige `phase_number == process.current_phase`: aquí eso ROMPERÍA un
        flujo legítimo que hoy funciona y es el uso normal de esta ruta, no una
        excepción -- el dictamen TARDÍO. Revisar hoy un acta de la fase 1 con el
        proceso ya en la fase 2 (o más adelante) es el caso de uso real de
        "Documentos" (bandeja de rezagados); `DocumentService.save` ya trata la
        fase del documento como la del TIPO (`dtype.phase_number`), no la del
        proceso, y esta guarda respeta la misma idea.

        Lo único que el corte a T-soft (spec 2026-09-21,
        `PhaseService._handoff_phase`) tiene que impedir es dictaminar un
        documento cuyo TIPO pertenece a una fase ya congelada
        (`dtype.phase_number >= _handoff_phase()`): las fases 1 y 2 se siguen
        dictaminando sin condición, tarde o no, mientras el corte no las
        alcance -- por debajo del corte el comportamiento de hoy no cambia ni
        un ápice. `dtype.phase_number` es nullable; un tipo CON fila pero SIN
        fase (`dtype is not None and dtype.phase_number is None`) sigue exento
        del corte a propósito -- no hay corte que aplicarle.

        Arreglo A4 (revision final 2026-09-21): si el TIPO ya no existe en el
        catálogo (`dtype is None` -- borrado o nunca sembrado), el respaldo es
        `doc.phase_number` (columna real de la fila, `nullable=False`: SIEMPRE
        está a mano). Antes, `dtype is None` dejaba pasar el dictamen SIN
        mirar nada más -- falla ABIERTO justo donde el propio repo fija
        "FALLA CERRADO" para el mismo tipo de ausencia
        (`phase_service.py:158-161`, `phase_number_for_code`).

        **Fase ya aprobada = dictamen congelado (2026-10-04, decisión del
        usuario).** Si el proceso ya pasó la fase del documento
        (`process.current_phase > fase del tipo`), NO se puede rechazar ni
        tocar uno ya `approved`: el alumno no puede volver a subirlo
        (`assert_student_can_act` cierra las fases anteriores) y nada regresa
        el proceso de fase, así que un rechazo tardío lo dejaba trabado — fuera
        de la cola de cotejo y sin forma de corregir. Lo único que sigue
        permitido es APROBAR uno que no lo esté (p. ej. la fase se movió con
        «Mover de fase» con documentos pendientes): eso solo destraba. Mismo
        criterio en la bandeja (`pages/documents.py::_body_ctx`, `phase_closed`).

        **Reemplazo en el cotejo (2026-10-15).** El rechazo de la jefatura en
        la fase 2 NO pasa por aquí: es `request_replacement`, con su permiso
        propio, y esta guarda sigue igual. Lo único nuevo: APROBAR limpia
        `replacement_requested_at` (cierra el reemplazo, haya resubida o no:
        aprobar un `rejected`+abierto = «el original sí sirve») y, si cerró
        uno, el evento lleva `"replacement": True` en el payload.

        **Revisión final (2026-10-15).** R8: la fila se lee BLOQUEADA
        (`_locked_document`), igual que en `save()`: aprobar y una subida en
        vuelo se serializan. R10: `expected_version` (opcional) es la versión
        que el personal VIO; si la fila trae otra, el alumno cambió el
        archivo entre tanto y se levanta `DocumentVersionChanged` sin
        escribir nada. Se compara con la fila bloqueada, así que no hay
        ventana entre comparar y dictaminar. Sin él (la bandeja Documentos),
        el comportamiento de siempre.
        """
        from itcj2.apps.titulatec.models import DocumentType, TitulationProcess
        from itcj2.apps.titulatec.services.phase_service import PhaseService

        doc = DocumentService._locked_document(db, process_id, type_code)
        if not doc:
            return False
        if expected_version is not None and doc.version != expected_version:
            raise DocumentVersionChanged(DocumentService.REPLACEMENT_VERSION_CHANGED_MSG)

        dtype = db.query(DocumentType).filter_by(code=type_code).first()
        fase_para_el_corte = dtype.phase_number if dtype is not None else doc.phase_number
        if (fase_para_el_corte is not None
                and fase_para_el_corte >= PhaseService._handoff_phase()):
            raise ValueError(PhaseService.HANDOFF_MSG)

        proc = db.get(TitulationProcess, process_id)
        actual = getattr(proc, "current_phase", None)
        if (fase_para_el_corte is not None
                and isinstance(actual, int) and not isinstance(actual, bool)
                and actual > fase_para_el_corte
                and (status == "rejected" or doc.review_status == "approved")):
            raise ValueError(DocumentService.PHASE_CLOSED_MSG)

        doc.review_status = status
        doc.review_note = note or None
        doc.reviewed_by_id = reviewer_id
        # `getattr`: los tests de unidad de este método pasan filas simuladas
        # sin la columna nueva.
        cerro_reemplazo = (status == "approved"
                           and getattr(doc, "replacement_requested_at", None) is not None)
        if cerro_reemplazo:
            doc.replacement_requested_at = None

        # El evento guarda el motivo porque `review_note` es un solo hueco: la
        # siguiente revision lo pisa y el «por que» del rechazo anterior se va.
        payload = {"type_code": type_code, "note": note or None}
        if cerro_reemplazo:
            payload["replacement"] = True
        DocumentService._log(
            db, process_id, reviewer_id,
            "document_approved" if status == "approved" else "document_rejected",
            doc.phase_number,
            payload,
        )

        if status == "rejected" and proc:
            from itcj2.apps.titulatec.services.notify import notify_student
            notify_student(db, proc.student_id, type="DOCUMENT_REJECTED",
                           title="Un documento necesita correcciones",
                           body=(note or "Revisa el documento rechazado y vuelve a subirlo."),
                           process_id=process_id, phase_number=1)

        # Correo (spec 2026-09-28 §5, #1): aprobado Y rechazado, al grupo
        # `docs:{pid}` -- sale en UN correo con los demás dictámenes (y con el
        # avance de la fase 1) cuando el grupo lleva la espera sin movimiento
        # (D7). El motivo va congelado en el payload por lo mismo que en el
        # evento. En esta transacción: si el commit falla, la fila se va con el
        # dictamen. Nombre del catálogo; si el tipo ya no está, su código.
        if proc:
            from itcj2.apps.titulatec.services.student_mail import StudentMail
            StudentMail.doc_reviewed(
                db, proc, type_code=type_code,
                doc_name=getattr(dtype, "name", None) or type_code,
                status=status, note=note or None)

        db.commit()
        return True

    # ------------------------------------------------- reemplazo en el cotejo
    # Spec 2026-10-15-titulatec-reemplazo-cotejo-design.md. En la cita de
    # cotejo (fase 2) el egresado a veces presenta en físico un documento
    # DISTINTO del que subió en la fase 1. `review` congela el dictamen de una
    # fase ya pasada (`PHASE_CLOSED_MSG`), así que la jefatura de Servicios
    # Escolares tiene su vía APARTE, con permiso propio: `request_replacement`.
    # Desde 2026-11-10 vale en CUALQUIER fase tras la 1 (`replacement_phase_ok`),
    # también con el egresado ya liberado, no solo en el cotejo.
    # «Reemplazo abierto» = `replacement_requested_at` no NULL Y no `approved`
    # (`replacement_open`, R7); lo cierra solo `review(status="approved")`.
    # Ciclo: approved -> (pide) rejected+abierto -> (sube) pending+abierto ->
    # (aprueba) approved, cerrado.
    @staticmethod
    def replacement_phase_ok(process, initial_docs_phase) -> bool:
        """¿El proceso admite reemplazos por su FASE? `active` y con la fase
        `initial_docs` ya cerrada (`current_phase` mayor que ella), en
        CUALQUIER fase posterior: el cotejo (spec 2026-10-15) y, desde
        2026-11-10, también ya liberado por Servicios Escolares (fase 3+, en
        manos de Titulación). PURO: el llamador resuelve `initial_docs_phase`
        del catálogo; None -> False (falla CERRADO).

        Lo usan `request_replacement`, `student_can_replace` y los botones
        «Pedir reemplazo» (bandeja, expediente, tablero del alumno).
        """
        actual = getattr(process, "current_phase", None)
        return (process is not None and process.status == "active"
                and isinstance(initial_docs_phase, int)
                and isinstance(actual, int) and not isinstance(actual, bool)
                and actual > initial_docs_phase)

    @staticmethod
    def request_replacement(db: Session, process_id: int, type_code: str, *,
                            note: str | None, actor_id: int):
        """La jefatura pide que el egresado vuelva a subir un documento de su
        fase 1 en cualquier fase posterior: la cita de cotejo (spec §4.1 y §5)
        o, desde 2026-11-10, ya liberado. Devuelve el `Document`.

        Exige, en este orden (cualquier otra cosa -> `ValueError` con un
        `REPLACEMENT_*_MSG` ASCII, SIN escribir nada): motivo no vacío tras
        `strip()` y de a lo más `REPLACEMENT_NOTE_MAX` caracteres; el proceso
        existe y está `active`; ya pasó la fase `initial_docs`
        (`replacement_phase_ok`; sin esa fase en el catálogo, falla CERRADO);
        el TIPO es de la fase `initial_docs`, está activo y pertenece al set
        del perfil (`initial_doc_types_for`); y el documento existe. La fila
        se bloquea (`with_for_update`) antes de escribir.

        R9 (revisión final 2026-10-15): ANTES de validar la fase se bloquea la
        fila del PROCESO (`FOR NO KEY UPDATE`, `key_share=True`, igual que
        `ProcessService.cancel`) y se relee. `PhaseService.approve_phase`
        toma el mismo bloqueo al liberar la fase 2, antes de su compuerta: o
        la liberación ve el reemplazo abierto y se niega, o este pedido ve el
        proceso ya en la fase 3 y el reemplazo queda abierto ahí (ya no hay
        compuerta que trabar). `NO KEY` no choca con el `FOR KEY SHARE` de
        los INSERT con FK al proceso (eventos, avisos).

        Escribe `rejected` + motivo + revisor y, SOLO si no estaba abierto,
        `replacement_requested_at = db_now()`: pedirlo otra vez (p. ej. el
        alumno subió el archivo equivocado) conserva la fecha original. Deja
        `ProcessEvent(document_replacement_requested)` en la fase ACTUAL del
        proceso (la bitácora lo espeja sola), el aviso in-app
        `DOCUMENT_REPLACEMENT_REQUESTED` (también de la fase actual: su liga
        abre esa tarjeta del tablero) y el correo de dictamen de siempre
        (`StudentMail.doc_reviewed`, grupo `docs:`). Commit propio.

        No mira permisos: eso es de la ruta (`titulatec.document.api.
        request_replacement`).
        """
        from itcj2.apps.titulatec.models import DocumentType, TitulationProcess
        from itcj2.apps.titulatec.services.notify import notify_student
        from itcj2.apps.titulatec.services.phase_service import PhaseService
        from itcj2.apps.titulatec.services.student_mail import StudentMail
        from itcj2.core.utils.timezone import db_now

        motivo = (note or "").strip()
        if not motivo:
            raise ValueError(DocumentService.REPLACEMENT_NOTE_REQUIRED_MSG)
        if len(motivo) > DocumentService.REPLACEMENT_NOTE_MAX:
            raise ValueError(DocumentService.REPLACEMENT_NOTE_TOO_LONG_MSG)

        # R9: el proceso bloqueado y releído tras el bloqueo (ver docstring).
        process = (db.query(TitulationProcess).filter_by(id=process_id)
                   .with_for_update(key_share=True).populate_existing().first())
        if process is None:
            raise ValueError(DocumentService.REPLACEMENT_NO_PROCESS_MSG)
        if process.status != "active":
            raise ValueError(DocumentService.REPLACEMENT_INACTIVE_MSG)
        fase_inicial = PhaseService.phase_number_for_code(db, "initial_docs")
        if not DocumentService.replacement_phase_ok(process, fase_inicial):
            raise ValueError(DocumentService.REPLACEMENT_PHASE1_OPEN_MSG)

        dtype = db.query(DocumentType).filter_by(code=type_code).first()
        if (dtype is None or dtype.phase_number != fase_inicial or not dtype.is_active
                or type_code not in DocumentService.initial_doc_types_for(db, process)):
            raise ValueError(DocumentService.REPLACEMENT_NOT_INITIAL_MSG)

        doc = DocumentService._locked_document(db, process.id, type_code)
        if doc is None:
            raise ValueError(DocumentService.REPLACEMENT_NO_DOC_MSG)

        doc.review_status = "rejected"
        doc.review_note = motivo
        doc.reviewed_by_id = actor_id
        if doc.replacement_requested_at is None:
            doc.replacement_requested_at = db_now()

        DocumentService._log(db, process.id, actor_id, "document_replacement_requested",
                             process.current_phase, {"type_code": type_code, "note": motivo})
        nombre = dtype.name or type_code
        notify_student(db, process.student_id, type="DOCUMENT_REPLACEMENT_REQUESTED",
                       title="Servicios Escolares te pidió reemplazar un documento",
                       body=f"{nombre}: {motivo}",
                       process_id=process.id, phase_number=process.current_phase)
        # El correo de dictamen de siempre: lleva a Documentos, que se abre en
        # modo reemplazo para este documento. Sin kind nuevo (spec §5).
        StudentMail.doc_reviewed(db, process, type_code=type_code, doc_name=nombre,
                                 status="rejected", note=motivo)
        db.commit()
        return doc

    # ------------------------------------------- subida por la jefa de SE
    @staticmethod
    def upload_on_behalf(db: Session, process_id: int, type_code: str, *,
                         prepared, actor_id: int):
        """La jefa de Servicios Escolares sube un documento de la fase 01 en
        nombre del egresado (spec 2026-12-03-titulatec-subida-por-jefa, D1-D4).
        Devuelve el `Document`.

        `prepared`: lo que devolvió `storage.prepare_document`, calculado FUERA
        de la transacción (como la subida del alumno). Exige, en este orden
        (`ValueError` ASCII, sin escribir nada): el proceso existe
        (`REPLACEMENT_NO_PROCESS_MSG`) y está `active` (`UPLOAD_ONBEHALF_
        INACTIVE_MSG`); el tipo es de la fase `initial_docs`, activo y del set
        del perfil (`UPLOAD_ONBEHALF_NOT_INITIAL_MSG`); `prepared.file_kind` es
        el del tipo (`UPLOAD_ONBEHALF_KIND_MSG`). `storage.write_document`
        puede levantar `StorageError` (no es `ValueError`).

        Vale en CUALQUIER fase con el proceso activo (D2): con la fase 01
        abierta llena o pisa el espacio; ya cerrada, reemplaza directo (sin la
        guarda R8 de `save()`). Queda `approved` por la jefa (D1), sin dictamen
        previo y con el reemplazo abierto CERRADO (`replacement_requested_at`
        a NULL). Bitácora: `document_uploaded` y `document_approved` con
        `by_staff: True` (el segundo con `replacement: True` si cerró uno),
        en la fase del tipo. Aviso in-app `DOCUMENT_UPLOADED_BY_STAFF` y el
        correo de dictamen de siempre (`doc_reviewed(by_staff=True)`, grupo
        `docs:`). Commit propio.

        Con el proceso EN la fase 01: `sync_initial_phase` y, si con esto
        quedan aprobados todos, el MISMO auto-avance 1->2 que la bandeja
        (`pages/documents.py::_cuerpo_review`); un `ValueError` de
        `approve_phase` (otro ya avanzó) se registra y no tumba la subida.

        R9: el proceso se bloquea igual que en `request_replacement`, así que
        se serializa con `approve_phase`. No mira permisos: eso es de la ruta
        (`titulatec.document.api.upload.on_behalf`).
        """
        from itcj2.apps.titulatec.models import Document, DocumentType, TitulationProcess
        from itcj2.apps.titulatec.services.notify import notify_student
        from itcj2.apps.titulatec.services.phase_service import PhaseService
        from itcj2.apps.titulatec.services.student_mail import StudentMail
        from itcj2.apps.titulatec.utils import storage

        process = (db.query(TitulationProcess).filter_by(id=process_id)
                   .with_for_update(key_share=True).populate_existing().first())
        if process is None:
            raise ValueError(DocumentService.REPLACEMENT_NO_PROCESS_MSG)
        if process.status != "active":
            raise ValueError(DocumentService.UPLOAD_ONBEHALF_INACTIVE_MSG)
        fase_inicial = PhaseService.phase_number_for_code(db, "initial_docs")
        dtype = db.query(DocumentType).filter_by(code=type_code).first()
        if (fase_inicial is None or dtype is None or dtype.phase_number != fase_inicial
                or not dtype.is_active
                or type_code not in DocumentService.initial_doc_types_for(db, process)):
            raise ValueError(DocumentService.UPLOAD_ONBEHALF_NOT_INITIAL_MSG)
        if prepared.file_kind != dtype.file_kind:
            raise ValueError(DocumentService.UPLOAD_ONBEHALF_KIND_MSG)

        doc = DocumentService._locked_document(db, process.id, type_code)
        period_code, control = DocumentService._storage_keys(db, process)
        meta = storage.write_document(prepared, period_code=period_code,
                                      control_number=control, type_code=type_code)
        cerro_reemplazo = doc is not None and DocumentService.replacement_open(
            doc.review_status, doc.replacement_requested_at)
        if doc is None:
            doc = Document(process_id=process.id, phase_number=dtype.phase_number,
                           type_code=type_code,
                           version=DocumentService._next_version(db, process.id, type_code))
            db.add(doc)
        else:
            doc.version = (doc.version or 1) + 1
        for campo in ("file_path", "original_name", "mime_type", "size_bytes"):
            setattr(doc, campo, meta[campo])
        doc.review_status = "approved"
        doc.review_note = None
        doc.reviewed_by_id = actor_id
        doc.uploaded_by_id = actor_id
        doc.replacement_requested_at = None
        db.flush()

        DocumentService._log(db, process.id, actor_id, "document_uploaded",
                             dtype.phase_number,
                             {"type_code": type_code, "original_name": doc.original_name,
                              "version": doc.version, "by_staff": True})
        aprobado = {"type_code": type_code, "note": None, "by_staff": True}
        if cerro_reemplazo:
            aprobado["replacement"] = True
        DocumentService._log(db, process.id, actor_id, "document_approved",
                             dtype.phase_number, aprobado)
        DocumentService.sync_initial_phase(db, process)

        nombre = dtype.name or type_code
        notify_student(db, process.student_id, type="DOCUMENT_UPLOADED_BY_STAFF",
                       title="Servicios Escolares subió un documento por ti",
                       body=f"{nombre}: quedó aprobado.",
                       process_id=process.id, phase_number=dtype.phase_number)
        StudentMail.doc_reviewed(db, process, type_code=type_code, doc_name=nombre,
                                 status="approved", note=None, by_staff=True)
        db.commit()

        if (PhaseService.can_transition(db, process, fase_inicial)
                and DocumentService.initial_docs_all_approved(db, process.id)):
            try:
                PhaseService.approve_phase(db, process, fase_inicial, actor_id)
            except ValueError as exc:
                # Otro ya avanzó (R14): la subida ya quedó en su commit. `commit()`
                # suelta el bloqueo de `approve_phase` (no `rollback()`: el harness).
                logger.info("auto-avance %s del proceso %s no aplicado: %s",
                            fase_inicial, process_id, exc)
                db.commit()
        db.refresh(doc)
        return doc

    # ---------------------------------------------- «reemplazo abierto» (R7)
    @staticmethod
    def replacement_open(status, requested_at) -> bool:
        """EL predicado de «reemplazo abierto» (Ruling R7 de la revisión final,
        2026-10-15): bandera `replacement_requested_at` no NULL **y**
        `review_status != "approved"`. PURO, sin `db`.

        Un `approved` con la bandera puesta es un reemplazo CERRADO. Normalmente
        no existe (`review(approved)` limpia la bandera), pero sí tras una
        reversa: el código viejo aprueba sin limpiarla (spec §9). Antes, la
        compuerta de la fase 2 lo contaba abierto y ese proceso quedaba
        trabado para siempre (aprobar de nuevo un `approved` de una fase pasada
        da `PHASE_CLOSED_MSG`), mientras la subida del alumno lo daba cerrado.

        Lo consultan TODOS los que deciden «abierto»: `open_replacements` (con
        su gemelo SQL `_replacement_open_sql`, y por él `replacement_gate_error`
        y los avisos del alumno), `student_can_replace`, `save()`,
        `initial_docs_approved_map(replacement_ok=)` y las banderas
        `replacement` de `pages/documents.py::_doc_states`,
        `pages/appointments.py::_detail_ctx` y `pages/admin.py::_detail_ctx`.
        No lo reimplementes: si la regla cambia, cambia aquí y en el SQL.
        """
        return requested_at is not None and status != "approved"

    @staticmethod
    def _replacement_open_sql():
        """`replacement_open` como filtro SQL, para no traer filas cerradas.
        `review_status` es `NOT NULL`, así que `!=` equivale exacto al de Python."""
        from sqlalchemy import and_

        from itcj2.apps.titulatec.models import Document
        return and_(Document.replacement_requested_at.isnot(None),
                    Document.review_status != "approved")

    @staticmethod
    def student_can_replace(db: Session, process, type_code: str) -> bool:
        """¿Puede el alumno SUBIR este documento de la fase 1 estando ya en una
        fase posterior? (spec §4.3; desde 2026-11-10 no solo en el cotejo).
        `replacement_phase_ok` (activo y fase 1 cerrada) y reemplazo ABIERTO
        en la fila (`replacement_open`, R7: bandera y no `approved`).
        `process=None` -> False.

        Es la excepción a `_phase_guard` SOLO para subir: borrar sigue negado
        fuera de la fase 1, y la guarda del set del perfil la sigue aplicando
        la ruta. Es la guarda RÁPIDA de la ruta, fuera de la transacción de la
        subida: `save()` la vuelve a exigir con la fila bloqueada (R8).
        """
        from itcj2.apps.titulatec.services.phase_service import PhaseService

        if process is None or process.status != "active":
            return False
        if not DocumentService.replacement_phase_ok(
                process, PhaseService.phase_number_for_code(db, "initial_docs")):
            return False
        doc = DocumentService.get_document(db, process.id, type_code)
        return doc is not None and DocumentService.replacement_open(
            doc.review_status, doc.replacement_requested_at)

    @staticmethod
    def open_replacements(db: Session, process_id: int) -> list[dict]:
        """Reemplazos ABIERTOS de un proceso, como dicts planos:
        `[{type_code, name, status, note, requested_at}]`.

        Orden: el del set de la fase 1 (`BASE_INITIAL_DOCS` y luego
        `POSGRADO_EXTRA_DOCS`, el mismo de `initial_doc_types`; un código fuera
        de esos dos, al final). No resuelve el perfil: un reemplazo solo se
        abre sobre un tipo del set (`request_replacement` lo valida), así que
        basta ese orden fijo. A lo más DOS consultas (documentos y nombres);
        sin reemplazos, una y lista vacía.

        `status` es `rejected` (pedido, sin resubir) o `pending` (el alumno ya
        lo subió). `note` es el `review_note` ACTUAL: el motivo mientras está
        `rejected`; `None` en cuanto el alumno resube (`save()` limpia el
        dictamen). El motivo original sigue en el evento
        `document_replacement_requested`.

        «Abierto» es el de `replacement_open` (R7), filtrado en SQL
        (`_replacement_open_sql`): un `approved` con la bandera vieja no sale,
        ni aquí ni, por tanto, en la compuerta de la fase 2 ni en los avisos.
        """
        from itcj2.apps.titulatec.models import Document, DocumentType

        filas = (db.query(Document.type_code, Document.review_status,
                          Document.review_note, Document.replacement_requested_at)
                 .filter(Document.process_id == process_id,
                         DocumentService._replacement_open_sql())
                 .all())
        if not filas:
            return []
        # Sin `is_active`: un tipo desactivado se sigue nombrando, no con su código.
        nombres = dict(db.query(DocumentType.code, DocumentType.name)
                       .filter(DocumentType.code.in_({f[0] for f in filas}))
                       .all())
        orden = {code: i for i, code in enumerate(
            DocumentService.BASE_INITIAL_DOCS + DocumentService.POSGRADO_EXTRA_DOCS)}
        filas = sorted(filas, key=lambda f: (orden.get(f[0], len(orden)), f[0]))
        return [
            {"type_code": code, "name": nombres.get(code) or code, "status": status,
             "note": nota, "requested_at": pedido_en}
            for code, status, nota, pedido_en in filas
        ]

    @staticmethod
    def replacement_gate_error(db: Session, process) -> str | None:
        """Motivo por el que la fase 2 NO puede liberarse por un reemplazo
        abierto, o None (spec §4.4, D4). Nombra los documentos con su nombre
        del catálogo, en el orden de `open_replacements`.

        Lo consulta `PhaseService._cotejo_gate_error` ANTES que los requisitos
        de cotejo, así que aplica a las dos vías de liberar la fase 2 (la cita
        y el expediente, que es también «Mover de fase»). Texto fijo en ASCII;
        los nombres traen acentos, y por eso las dos rutas pasan el mensaje por
        `_hdr()` (percent-encode), igual que con los requisitos.
        """
        abiertos = DocumentService.open_replacements(db, process.id)
        if not abiertos:
            return None
        nombres = ", ".join(a["name"] for a in abiertos)
        return f"No se puede liberar la fase 02: falta aprobar el reemplazo de: {nombres}."

    @staticmethod
    def delete(db: Session, process_id: int, type_code: str,
               *, actor_id: int | None = None) -> bool:
        """Borra la fila Y el archivo. Deja evento: un hueco sin explicacion en el
        expediente se lee como «nunca lo subio».

        Tarea 1 (2026-09-28): si el tipo borrado es de la fase `initial_docs`,
        sincroniza esa fase (`sync_initial_phase`) -- perder uno de los 3 puede
        devolverla de `in_review` a `in_progress`.
        """
        from itcj2.apps.titulatec.models import TitulationProcess
        from itcj2.apps.titulatec.services.phase_service import PhaseService
        from itcj2.apps.titulatec.utils import storage

        doc = DocumentService.get_document(db, process_id, type_code)
        if not doc:
            return False
        phase_number = doc.phase_number
        storage.delete_document_file(doc.file_path)
        db.delete(doc)
        DocumentService._log(db, process_id, actor_id, "document_deleted",
                             phase_number, {"type_code": type_code})
        if phase_number == PhaseService.phase_number_for_code(db, "initial_docs"):
            # `SessionLocal` de producción es autoflush=False
            # (`itcj2/database.py`): sin este flush, el DELETE de `doc` no
            # habría llegado a la BD todavía y `sync_initial_phase` contaría
            # el documento que se acaba de borrar.
            db.flush()
            process = db.get(TitulationProcess, process_id)
            if process:
                DocumentService.sync_initial_phase(db, process)
        db.commit()
        return True
