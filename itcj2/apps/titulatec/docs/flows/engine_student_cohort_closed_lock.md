# Cierre de convocatoria: el alumno queda en solo consulta

> **Objetivo:** pasado el cierre de la convocatoria, el egresado ve su estatus pero ya no cambia nada; nadie libera ni cobra el no adeudo de biblioteca y no sale ningún recordatorio. El resto del personal sigue trabajando igual.

> **Provisional (2026-11-29; Biblioteca, Caja y recordatorios 2026-11-30).** Solución rápida para el cierre del 27-nov-2026. Cómo arranca la siguiente convocatoria (qué se recicla del avance) está pendiente de diseño, y `closes_at` es en realidad el cierre del REGISTRO: hay que separarlo del fin de la convocatoria.

| | |
|---|---|
| **Actor(es)** | 👤 alumno · 👤 Biblioteca · 👤 Caja (lo sufren) · 🤖 sistema (lo decide) |
| **Permiso(s)** | ninguno nuevo |
| **Trigger** | el reloj: `db_now()` pasa el `closes_at` de la convocatoria |
| **Precondiciones** | ninguna convocatoria `status='open'` dentro de `[opens_at, closes_at]` |
| **Estado final** | sin cambios en BD: el candado se calcula en cada petición |

## Regla

`CohortService.student_writes_open(db)`: el alumno escribe solo si **alguna** convocatoria `open` está en su ventana (mismo predicado al minuto que el formulario público, `is_public_enrollment_open`).

- **Global, no por la convocatoria del proceso:** un proceso reanudado conserva su `cohort_id` viejo (`CohortService.set_window`), así que al abrir la siguiente se desbloquea con todos.
- **No es `status='closed'`:** cerrar la convocatoria pasa los `active` a `on_hold`, y eso frena también al personal (aprobar fase, revisar documentos, agenda). Este candado no toca el estado de nada.
- Sin DML ni migración: lo gobierna la fecha de cierre que Servicios Escolares edita en la web (Convocatorias → Resumen).

## Dónde se aplica

| Capa | Qué hace con el candado puesto |
|---|---|
| `pages/student.py` · `_ClosedCohortRoute` (clase de ruta del router) | Toda petición: deja `request.state.tt_student_locked`. Método no seguro (POST/DELETE/…): **400 + `X-Tt-Error`** con `CohortService.STUDENT_CLOSED_MSG`, antes de la ruta. Cubre las rutas nuevas del router sin tocarlas. |
| `pages/nav.py` · `render_titulatec` | Expone `student_locked` (y `STUDENT_CLOSED_MSG`) a toda plantilla. |
| `student/base_student.html` | Aviso fijo arriba: «La convocatoria ya finalizó. Mantente al pendiente el próximo semestre para la siguiente convocatoria.» |
| `partials/document_slot.html` | Slot en `readonly`: sin subir, sin borrar; el motivo de un rechazo se sigue viendo. |
| `pages/student.py` · `formato_b` (GET) | 302 al tablero (sin `?fase=`) antes de `get_or_create`, que escribiría la fila. |
| `student/documents.html` | Sin el aviso de estado al pie («sube/corrige»). |
| `partials/cita_card.html` | Sin confirmar, pedir cambio ni cancelar; sin cita: «Sin cita de cotejo» en vez de «Te toca agendar». |
| `partials/student/_cita_panel.html` | Sin selector de horas ni la frase de por qué no puede agendar. |
| `partials/student/_replacement_notice.html` | Sin el botón «Subir reemplazo». |
| `student/dashboard.html` · no adeudo | Sin «Pasa a Caja a pagar…»: «tu Constancia de no adeudo queda como está». `_cita_panel.html`: sin «puedes pagar en Caja». |
| `services/mail_reminders.py` · `run` | `{"closed": True}`: no encola NINGÚN recordatorio (cita, documentos, encuesta, pago) ni su aviso in-app. Reloj real, no el `now` del barrido. |
| `services/library_clearance_service.py` · `_assert_cohort_open` | `ValueError` con `MSG_CONVOCATORIA_CERRADA` (las rutas lo vuelven **400 + `X-Tt-Error`**) en Registrar/Corregir, Constancia previa (Biblioteca, cotejo y expediente), Observar, Activar y Registrar pago. El lote «Sin adeudo» omite cada fila con ese motivo. **Siguen:** Revertir pago, Revertir, Deshacer previa, y la previa IMPORTADA (`by="import"`, dentro de la inscripción). |
| `admin/partials/library_body.html` · `cashier_body.html` | Aviso «Convocatoria finalizada» (`cohort_closed`); sin botones que liberen ni cobren; las reversas se quedan. |
| `_appt_attend.html` · `_exp_phase.html` | «Constancia previa…» solo con `prior_open`; «Deshacer» sigue con `can_register_prior`. |
| `services/mail_compose.py` · `_compose_library_reverted` | El correo de una reversa sale, pero sin «acude a Caja» ni «volverá a revisar» (`closed` en la plantilla `library_reverted.html`). |

## Qué NO cubre

- Rutas del personal: no pasan por este router. Fuera de Biblioteca y Caja, el personal sigue con todo (revisar documentos, cotejo, dictaminar fases, GTV).
- Encuesta de egresados (`pages/public.py`): tiene su propio `open/closed` en la pestaña Encuestas.
- Inscripción pública: ya la cierra `is_public_enrollment_open`; el seguimiento (`accepts_enrollment_followup`) sigue con `status='open'`.
- Avisos que dispara el personal (p. ej. rechazar un documento) siguen diciendo «súbelo de nuevo».

## Flujos relacionados

- ← [Guarda de fase del alumno](engine_student_phase_lock.md) — la otra guarda de las mismas rutas (por fase).
- [Inscripción pública](xcut_public_enrollment.md) — la ventana de la convocatoria.
- [Correos al egresado](xcut_student_email_notifications.md) — recordatorios.

Tests: `tests/fastapi/titulatec/test_cierre_solo_consulta.py`, `test_cierre_biblioteca_caja.py`, `test_mail_reminders.py::test_convocatoria_cerrada_calla_todos_los_recordatorios`.
