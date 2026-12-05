/**
 * Detalle de Equipo de Inventario
 * Muestra información completa, historial, tickets y acciones
 */

(function () {
    'use strict';

    // ==================== BS5 MODAL HELPERS (sin jQuery) ====================
    function modalShow(id) { bootstrap.Modal.getOrCreateInstance(document.getElementById(id)).show(); }
    function modalHide(id) {
        const el = document.getElementById(id);
        if (el) { try { bootstrap.Modal.getInstance(el)?.hide(); } catch (_) { /* ignore */ } }
    }
    function modalDispose(id) {
        const el = document.getElementById(id);
        if (el) { try { bootstrap.Modal.getInstance(el)?.dispose(); } catch (_) { /* ignore */ } }
    }

    // ==================== ESTADO DEL MÓDULO ====================
    let currentItem = null;
    let itemHistory = [];
    let itemTickets = [];
    let departmentUsers = [];
    let predecessorDebounce = null;
    let selectedPredecessorId = null;

    // Datos desde data-*
    let ITEM_ID = null;
    let CAN_EDIT = false;
    let IS_ADMIN = false;

    // Refs para listeners de tab
    let _historyTabHandler = null;
    let _ticketsTabHandler = null;
    let _versionsTabHandler = null;

    // ==================== INIT / DESTROY ====================
    function init() {
        const root = document.querySelector('[data-hd-page]');
        ITEM_ID = root ? parseInt(root.dataset.itemId) : null;
        CAN_EDIT = root ? root.dataset.canEdit === 'true' : false;
        IS_ADMIN = root ? root.dataset.isAdmin === 'true' : false;

        // Botón "Volver": registro compartido (pages/origins.py). La versión anterior
        // dependía de document.referrer, que bajo navegación morph apunta a la última
        // carga completa, y dejaba el botón OCULTO en entrada directa o desde una
        // notificación. Con un default declarado siempre hay a dónde volver.
        window.HelpdeskUtils.initBackButton('inventory_items');

        loadItemDetail();
        setupEventListeners();
    }

    function destroy() {
        // Remover listeners de tabs
        const historyTab = document.getElementById('history-tab');
        const ticketsTab = document.getElementById('tickets-tab');
        const versionsTab = document.getElementById('versions-tab');
        if (historyTab && _historyTabHandler) historyTab.removeEventListener('shown.bs.tab', _historyTabHandler);
        if (ticketsTab && _ticketsTabHandler) ticketsTab.removeEventListener('shown.bs.tab', _ticketsTabHandler);
        if (versionsTab && _versionsTabHandler) versionsTab.removeEventListener('shown.bs.tab', _versionsTabHandler);

        // Cancelar debounce
        if (predecessorDebounce) { clearTimeout(predecessorDebounce); predecessorDebounce = null; }

        // Dispose modales
        modalDispose('editBasicInfoModal');
        modalDispose('editSpecsModal');
        modalDispose('assignUserModal');
        modalDispose('changeStatusModal');
        modalDispose('deactivateModal');
        modalDispose('editLockedFieldModal');
        modalDispose('unlockItemModal');
        modalDispose('linkPredecessorModal');

        // Reset estado
        currentItem = null;
        itemHistory = [];
        itemTickets = [];
        departmentUsers = [];
        predecessorDebounce = null;
        selectedPredecessorId = null;
        ITEM_ID = null;
        CAN_EDIT = false;
        IS_ADMIN = false;
        _historyTabHandler = null;
        _ticketsTabHandler = null;
        _versionsTabHandler = null;
    }

    // ==================== SETUP ====================
    function setupEventListeners() {
        const historyTab = document.getElementById('history-tab');
        const ticketsTab = document.getElementById('tickets-tab');
        const versionsTab = document.getElementById('versions-tab');

        _historyTabHandler = function () { if (itemHistory.length === 0) loadHistory(); };
        _ticketsTabHandler = function () { if (itemTickets.length === 0) loadTickets(); };
        _versionsTabHandler = function () { if (currentItem) loadVersionChain(); };

        if (historyTab) historyTab.addEventListener('shown.bs.tab', _historyTabHandler);
        if (ticketsTab) ticketsTab.addEventListener('shown.bs.tab', _ticketsTabHandler);
        if (versionsTab) versionsTab.addEventListener('shown.bs.tab', _versionsTabHandler);

        document.getElementById('edit-basic-form').addEventListener('submit', handleEditBasic);
        document.getElementById('edit-specs-form').addEventListener('submit', handleEditSpecs);
        document.getElementById('assign-user-form').addEventListener('submit', handleAssignUser);
        document.getElementById('change-status-form').addEventListener('submit', handleChangeStatus);
        document.getElementById('deactivate-form').addEventListener('submit', handleDeactivate);

        const lockedFieldForm = document.getElementById('edit-locked-field-form');
        if (lockedFieldForm) lockedFieldForm.addEventListener('submit', handleEditLockedField);

        const unlockForm = document.getElementById('unlock-item-form');
        if (unlockForm) unlockForm.addEventListener('submit', handleUnlockItem);

        const predecessorSearch = document.getElementById('predecessor-search-input');
        if (predecessorSearch) {
            predecessorSearch.addEventListener('input', () => {
                clearTimeout(predecessorDebounce);
                predecessorDebounce = setTimeout(() => searchPredecessorItems(predecessorSearch.value.trim()), 350);
            });
        }

        const btnConfirmPred = document.getElementById('btn-confirm-predecessor');
        if (btnConfirmPred) btnConfirmPred.addEventListener('click', confirmLinkPredecessor);
    }

    // ==================== CARGAR DATOS PRINCIPALES ====================
    async function loadItemDetail() {
        try {
            const response = await fetch(`/api/help-desk/v2/inventory/items/${ITEM_ID}`, {
                headers: { 'Authorization': `Bearer ${localStorage.getItem('access_token')}` }
            });

            if (!response.ok) {
                if (response.status === 404) { showNotFound(); return; }
                if (response.status === 403) { showForbidden(); return; }
                throw new Error('Error al cargar equipo');
            }

            const result = await response.json();
            currentItem = result.data;

            renderItemDetail(currentItem);
            hideLoading();
        } catch (error) {
            console.error('Error:', error);
            showError('No se pudo cargar la información del equipo');
        }
    }

    // ==================== RENDERIZADO PRINCIPAL ====================
    function renderItemDetail(item) {
        const categoryIcon = item.category?.icon || 'fas fa-desktop';
        document.getElementById('header-icon').className = categoryIcon;
        document.getElementById('header-inventory-number').textContent = item.inventory_number;
        document.getElementById('header-description').textContent =
            `${item.brand || ''} ${item.model || ''}`.trim() || 'Sin información de marca/modelo';

        renderStatusBadge(item);
        renderActionButtons(item);
        renderGeneralInfo(item);
        renderLocationInfo(item);
        renderWarrantyInfo(item);
        renderMaintenanceInfo(item);
        renderSpecifications(item);
        renderNotes(item);
        loadVersionChain();

        document.getElementById('main-content').style.display = 'block';
    }

    function renderStatusBadge(item) {
        const container = document.getElementById('status-badge-container');
        const statusInfo = getStatusInfo(item.status);

        // text-bg-* (Bootstrap 5.3) resuelve el color de texto con contraste
        // correcto por variante — bg-warning/bg-info + text-white (el patrón
        // anterior) caía por debajo de 4.5:1. Ver crítica impeccable P2.
        const lockBadge = item.is_locked
            ? `<span class="badge text-bg-warning hd-badge-lg"
                   title="Bloqueado por campaña validada${item.validated_at ? ' el ' + formatDate(item.validated_at) : ''}">
                   <i class="fas fa-lock"></i> Bloqueado
               </span>`
            : '';

        const deptBadge = item.department?.name
            ? `<span class="badge text-bg-light border hd-badge-lg">
                   <i class="fas fa-building me-1"></i>${escapeHtml(item.department.name)}
               </span>`
            : '';

        const assignedBadge = item.is_assigned_to_user && item.assigned_to_user
            ? `<span class="badge text-bg-primary hd-badge-lg">
                   <i class="fas fa-user me-1"></i>${escapeHtml(item.assigned_to_user.full_name)}
               </span>`
            : `<span class="badge text-bg-light border hd-badge-lg">
                   <i class="fas fa-building-user me-1"></i>Global del depto.
               </span>`;

        container.innerHTML = `
            <span class="badge text-bg-${statusInfo.color} hd-badge-lg">
                <span class="status-indicator"></span>${escapeHtml(statusInfo.text)}
            </span>
            ${lockBadge}
            ${deptBadge}
            ${assignedBadge}
        `;
    }

    // Solo dos acciones visibles (las más frecuentes: crear ticket + editar);
    // el resto vive en un kebab — 5-6 botones del mismo peso visual no dejaban
    // ver cuál era la acción primaria (crítica impeccable P1).
    function renderActionButtons(item) {
        const container = document.getElementById('header-actions');

        const createTicketBtn = `
            <a href="/help-desk/user/create?item=${Number(item.id)}" class="btn btn-success btn-sm">
                <i class="fas fa-plus-circle"></i> <span class="d-none d-sm-inline">Crear Ticket</span>
            </a>`;

        if (!CAN_EDIT) {
            container.innerHTML = createTicketBtn;
            return;
        }

        const secondary = [];
        secondary.push({ icon: 'fa-toggle-on', label: 'Cambiar Estado', action: 'openChangeStatusModal()' });
        secondary.push(item.is_assigned_to_user
            ? { icon: 'fa-user-times', label: 'Liberar Equipo', action: 'unassignUser()' }
            : { icon: 'fa-user-plus', label: 'Asignar a Usuario', action: 'openAssignModal()' });
        if (item.is_active) {
            secondary.push({ icon: 'fa-trash-alt', label: 'Dar de Baja', action: 'openDeactivateModal()', danger: true });
        }
        if (IS_ADMIN && item.is_locked) {
            secondary.push({ icon: 'fa-lock-open', label: 'Desbloquear Equipo', action: 'openUnlockModal()', danger: true });
        }

        let prevDanger = false;
        const menuItems = secondary.map((a) => {
            const divider = a.danger && !prevDanger ? '<li><hr class="dropdown-divider"></li>' : '';
            prevDanger = !!a.danger;
            const cls = a.danger ? 'dropdown-item text-danger' : 'dropdown-item';
            return `${divider}<li><a class="${cls}" href="#" onclick="${a.action}; return false;">
                        <i class="fas ${a.icon} fa-fw"></i> ${a.label}
                    </a></li>`;
        }).join('');

        container.innerHTML = `
            ${createTicketBtn}
            <button class="btn btn-primary btn-sm" onclick="openEditModal()">
                <i class="fas fa-edit"></i> <span class="d-none d-sm-inline">Editar</span>
            </button>
            <div class="dropdown">
                <button class="btn btn-outline-secondary btn-sm" type="button" data-bs-toggle="dropdown" aria-expanded="false" aria-label="Más acciones">
                    <i class="fas fa-ellipsis-v"></i>
                </button>
                <ul class="dropdown-menu dropdown-menu-end">
                    ${menuItems}
                </ul>
            </div>
        `;
    }

    function _lockedFieldBtn(field, label, currentVal) {
        if (!IS_ADMIN || !currentItem.is_locked) return '';
        return `<button type="button" class="btn btn-xs btn-outline-warning ms-2 py-0 px-1"
                    title="Editar campo bloqueado"
                    onclick="openEditLockedField(${escapeHtml(JSON.stringify(field))},${escapeHtml(JSON.stringify(label))},${escapeHtml(JSON.stringify(currentVal || ''))})">
                    <i class="fas fa-lock-open" style="font-size:.7rem;"></i>
                </button>`;
    }

    function renderGeneralInfo(item) {
        const container = document.getElementById('general-info');
        container.innerHTML = `
            <div class="info-label">Número de Inventario</div>
            <div class="info-value d-flex align-items-center">
                ${escapeHtml(item.inventory_number)}
                ${_lockedFieldBtn('inventory_number', 'Número de Inventario', item.inventory_number)}
            </div>

            <div class="info-label">Categoría</div>
            <div class="info-value">
                <i class="${escapeHtml(item.category?.icon || 'fas fa-box')} me-2"></i>
                ${escapeHtml(item.category?.name || 'N/A')}
            </div>

            <div class="info-label">Marca</div>
            <div class="info-value ${item.brand ? '' : 'empty'} d-flex align-items-center">
                ${escapeHtml(item.brand || 'No especificada')}
                ${_lockedFieldBtn('brand', 'Marca', item.brand)}
            </div>

            <div class="info-label">Modelo</div>
            <div class="info-value ${item.model ? '' : 'empty'} d-flex align-items-center">
                ${escapeHtml(item.model || 'No especificado')}
                ${_lockedFieldBtn('model', 'Modelo', item.model)}
            </div>

            <div class="info-label">Serial Proveedor</div>
            <div class="info-value ${item.supplier_serial ? '' : 'empty'} d-flex align-items-center">
                ${escapeHtml(item.supplier_serial || 'No registrado')}
                ${_lockedFieldBtn('supplier_serial', 'Serial Proveedor', item.supplier_serial)}
            </div>

            <div class="info-label">Serial ITCJ / Activo</div>
            <div class="info-value ${item.itcj_serial ? '' : 'empty'} d-flex align-items-center">
                ${escapeHtml(item.itcj_serial || 'No registrado')}
                ${_lockedFieldBtn('itcj_serial', 'Serial ITCJ', item.itcj_serial)}
            </div>

            <div class="info-label">ID TecNM</div>
            <div class="info-value ${item.id_tecnm ? '' : 'empty'} d-flex align-items-center">
                ${escapeHtml(item.id_tecnm || 'No registrado')}
                ${_lockedFieldBtn('id_tecnm', 'ID TecNM', item.id_tecnm)}
            </div>

            <div class="info-label">Fecha de Adquisición</div>
            <div class="info-value ${item.acquisition_date ? '' : 'empty'}">
                ${item.acquisition_date ? formatDate(item.acquisition_date) : 'No registrada'}
            </div>

            <div class="info-label">Registrado Por</div>
            <div class="info-value">
                ${escapeHtml(item.registered_by?.full_name || 'N/A')}
                <small class="text-muted d-block">${formatDateTime(item.registered_at)}</small>
            </div>

            <div class="info-label">Última Verificación</div>
            <div class="info-value ${item.last_verified_at ? '' : 'empty'} mb-0">
                ${item.last_verified_at ? formatDate(item.last_verified_at) : 'Nunca verificado'}
                ${item.last_verified_by?.full_name ? `<small class="text-muted d-block">Por: ${escapeHtml(item.last_verified_by.full_name)}</small>` : ''}
            </div>
        `;
    }

    function renderLocationInfo(item) {
        const container = document.getElementById('location-info');
        container.innerHTML = `
            <div class="info-label">Departamento</div>
            <div class="info-value">
                <i class="fas fa-building me-2 text-primary"></i>
                ${escapeHtml(item.department?.name || 'N/A')}
            </div>

            <div class="info-label">Ubicación Específica</div>
            <div class="info-value ${item.location_detail ? '' : 'empty'}">
                <i class="fas fa-map-marker-alt me-2 text-danger"></i>
                ${escapeHtml(item.location_detail || 'No especificada')}
            </div>

            <div class="info-label">Estado de Asignación</div>
            <div class="info-value">
                ${item.is_assigned_to_user ? `
                    <div class="alert alert-info mb-0 py-2">
                        <i class="fas fa-user-check me-2"></i>
                        <strong>Asignado a:</strong> ${escapeHtml(item.assigned_to_user.full_name)}
                        <br>
                        <small class="text-muted">
                            Fecha: ${formatDateTime(item.assigned_at)}<br>
                            Por: ${escapeHtml(item.assigned_by?.full_name || 'N/A')}
                        </small>
                    </div>
                ` : `
                    <span class="badge text-bg-secondary">Global del Departamento</span>
                `}
            </div>

            <div class="info-label mb-0">Tickets Relacionados</div>
            <div class="info-value mb-0">
                <span class="badge text-bg-info">${Number(item.tickets_count) || 0} Total</span>
                ${item.active_tickets_count > 0 ? `
                    <span class="badge text-bg-warning">${Number(item.active_tickets_count)} Activos</span>
                ` : ''}
            </div>
        `;
    }

    function renderWarrantyInfo(item) {
        const card = document.getElementById('warranty-card');
        const container = document.getElementById('warranty-info');
        // Semáforo: el estado se comunica con el color de fondo de TODA la
        // tarjeta (clases Bootstrap *-subtle) — no con un border-left decorativo
        // (patrón desaconsejado, colapsa a un color y a otro distinto dentro de
        // la propia tarjeta a la vez). CAN_EDIT ofrece la salida directa al modal
        // de edición en vez de un estado vacío sin acción.
        card.classList.remove('hd-warranty-warning', 'hd-warranty-expired');

        if (!item.warranty_expiration) {
            const cta = CAN_EDIT
                ? '<button type="button" class="btn btn-sm btn-outline-primary mt-2" onclick="openEditModal()"><i class="fas fa-plus"></i> Agregar información</button>'
                : '';
            container.innerHTML = `
                <div class="text-center text-muted py-3">
                    <i class="fas fa-info-circle fa-2x mb-2"></i>
                    <p class="mb-0 small">No hay información de garantía registrada</p>
                    ${cta}
                </div>
            `;
            return;
        }

        if (item.is_under_warranty) {
            const days = item.warranty_days_remaining;
            let alertClass = 'success';
            let icon = 'check-circle';
            if (days <= 30) {
                alertClass = 'warning';
                icon = 'exclamation-triangle';
                card.classList.add('hd-warranty-warning');
            }
            container.innerHTML = `
                <div class="alert alert-${alertClass} mb-0 py-2">
                    <i class="fas fa-${icon} me-2"></i>
                    <strong>Garantía Vigente</strong><br>
                    <span class="h5 mb-0">${Number(days)} días restantes</span><br>
                    <small class="text-muted">Vence: ${formatDate(item.warranty_expiration)}</small>
                </div>
            `;
        } else {
            card.classList.add('hd-warranty-expired');
            container.innerHTML = `
                <div class="alert alert-danger mb-0 py-2">
                    <i class="fas fa-times-circle me-2"></i>
                    <strong>Garantía Vencida</strong><br>
                    <small class="text-muted">Venció: ${formatDate(item.warranty_expiration)}</small>
                </div>
            `;
        }
    }

    function renderMaintenanceInfo(item) {
        const container = document.getElementById('maintenance-info');

        if (!item.maintenance_frequency_days && !item.last_maintenance_date) {
            const cta = CAN_EDIT
                ? '<button type="button" class="btn btn-sm btn-outline-primary mt-2" onclick="openEditModal()"><i class="fas fa-plus"></i> Configurar plan</button>'
                : '';
            container.innerHTML = `
                <div class="text-center text-muted py-3">
                    <i class="fas fa-tools fa-2x mb-2"></i>
                    <p class="mb-0 small">No hay plan de mantenimiento configurado</p>
                    ${cta}
                </div>
            `;
            return;
        }

        let html = '';

        if (item.last_maintenance_date) {
            html += `
                <div class="info-label">Último Mantenimiento</div>
                <div class="info-value">${formatDate(item.last_maintenance_date)}</div>
            `;
        }

        if (item.maintenance_frequency_days) {
            html += `
                <div class="info-label">Frecuencia</div>
                <div class="info-value">Cada ${Number(item.maintenance_frequency_days)} días</div>
            `;
        }

        if (item.next_maintenance_date) {
            const isOverdue = item.needs_maintenance;
            html += `
                <div class="info-label mb-0">Próximo Mantenimiento</div>
                <div class="info-value mb-0">
                    <div class="alert alert-${isOverdue ? 'danger' : 'info'} mb-0 py-2">
                        <i class="fas fa-${isOverdue ? 'exclamation-triangle' : 'calendar-alt'} me-2"></i>
                        ${formatDate(item.next_maintenance_date)}
                        ${isOverdue ? '<br><small><strong>¡Vencido!</strong></small>' : ''}
                    </div>
                </div>
            `;
        }

        container.innerHTML = html;
    }

    function renderSpecifications(item) {
        const container = document.getElementById('specs-container');
        const specTemplate = item.category?.spec_template || {};

        const editButton = CAN_EDIT ? `
            <div class="d-flex justify-content-end mb-3">
                <button class="btn btn-sm btn-outline-primary" onclick="openEditSpecsModal()">
                    <i class="fas fa-edit"></i> Editar Especificaciones
                </button>
            </div>
        ` : '';

        if (!item.specifications || Object.keys(item.specifications).length === 0) {
            container.innerHTML = editButton + `
                <div class="text-center text-muted py-4">
                    <i class="fas fa-microchip fa-2x mb-3"></i>
                    <p class="mb-0">No hay especificaciones técnicas registradas</p>
                </div>
            `;
            return;
        }

        // Tabla de definición (label | valor) en vez de chips de media anchura:
        // en la columna principal (col-lg-8) el ancho real ahora sirve para algo
        // — antes cada chip .spec-badge dejaba ~70% de su caja vacío para un
        // valor de una palabra. Ver crítica impeccable P1.
        const rows = Object.entries(item.specifications).map(([key, value]) => {
            const label = specTemplate[key]?.label || formatSpecLabel(key);
            const displayValue = formatSpecValue(value);
            return `
                <tr>
                    <th scope="row" class="hd-spec-label">${escapeHtml(label)}</th>
                    <td>${displayValue}</td>
                </tr>
            `;
        }).join('');

        container.innerHTML = editButton + `
            <div class="table-responsive">
                <table class="table table-sm hd-spec-table mb-0">
                    <tbody>${rows}</tbody>
                </table>
            </div>
        `;
    }

    function renderNotes(item) {
        const container = document.getElementById('notes-container');

        if (!item.notes || item.notes.trim() === '') {
            container.innerHTML = `
                <div class="text-center text-muted py-4">
                    <i class="fas fa-sticky-note fa-2x mb-3"></i>
                    <p class="mb-0">No hay notas adicionales</p>
                </div>
            `;
            return;
        }

        container.innerHTML = `
            <div class="alert alert-light">
                <p class="mb-0" style="white-space: pre-wrap;">${escapeHtml(item.notes)}</p>
            </div>
        `;
    }

    // ==================== HISTORIAL ====================
    async function loadHistory() {
        try {
            const response = await fetch(`/api/help-desk/v2/inventory/history/item/${ITEM_ID}?limit=50`, {
                headers: { 'Authorization': `Bearer ${localStorage.getItem('access_token')}` }
            });

            if (!response.ok) throw new Error('Error al cargar historial');

            const result = await response.json();
            itemHistory = result.data.history;

            document.getElementById('history-count').textContent = itemHistory.length;
            renderHistory(itemHistory);
        } catch (error) {
            console.error('Error:', error);
            const errorMessage = error.message.includes('Failed to fetch')
                ? 'No se pudo conectar con el servidor. Verifica tu conexión.'
                : 'No se pudo cargar el historial';
            document.getElementById('history-container').innerHTML = `
                <div class="alert alert-danger">
                    <i class="fas fa-exclamation-triangle"></i>
                    ${errorMessage}
                </div>
            `;
        }
    }

    function renderHistory(history) {
        const container = document.getElementById('history-container');

        if (history.length === 0) {
            container.innerHTML = `
                <div class="text-center text-muted py-4">
                    <i class="fas fa-history fa-2x mb-3"></i>
                    <p class="mb-0">No hay historial registrado</p>
                </div>
            `;
            return;
        }

        let html = '<div class="audit-timeline">';

        history.forEach((event, idx) => {
            const meta = getEventMeta(event.event_type);
            const diffBlock = renderEventDiff(event);
            const ticketLink = event.related_ticket
                ? `<a href="/help-desk/user/tickets/${Number(event.related_ticket.id)}" class="badge text-bg-info ms-1">
                       <i class="fas fa-ticket-alt"></i> #${escapeHtml(event.related_ticket.ticket_number || event.related_ticket.id)}
                   </a>`
                : '';
            const ipBadge = event.ip_address
                ? `<small class="text-muted ms-2"><i class="fas fa-network-wired"></i> ${escapeHtml(event.ip_address)}</small>`
                : '';

            html += `
                <div class="audit-event d-flex gap-3 pb-3 ${idx === history.length - 1 ? '' : 'border-bottom mb-3'}">
                    <div class="audit-icon flex-shrink-0">
                        <div class="rounded-circle d-flex align-items-center justify-content-center bg-${meta.color} bg-opacity-25 text-${meta.color}"
                             style="width:42px; height:42px;">
                            <i class="fas ${meta.icon}"></i>
                        </div>
                    </div>
                    <div class="flex-grow-1">
                        <div class="d-flex justify-content-between flex-wrap align-items-start">
                            <div>
                                <strong class="text-${meta.color}">${escapeHtml(event.event_description || meta.label || event.event_type)}</strong>
                                ${ticketLink}
                            </div>
                            <small class="text-muted">${formatDateTime(event.timestamp)}</small>
                        </div>
                        <div class="small text-muted mt-1">
                            <i class="fas fa-user"></i> ${escapeHtml(event.performed_by?.full_name || 'Sistema')}
                            ${ipBadge}
                        </div>
                        ${event.notes ? `<p class="mb-0 mt-2 small fst-italic">${escapeHtml(event.notes)}</p>` : ''}
                        ${diffBlock}
                    </div>
                </div>
            `;
        });

        html += '</div>';
        container.innerHTML = html;
    }

    function renderEventDiff(event) {
        const oldV = event.old_value;
        const newV = event.new_value;
        if (!oldV && !newV) return '';

        const oldObj = (oldV && typeof oldV === 'object') ? oldV : {};
        const newObj = (newV && typeof newV === 'object') ? newV : {};
        const keys = new Set([...Object.keys(oldObj), ...Object.keys(newObj)]);
        if (keys.size === 0) return '';

        let rows = '';
        for (const k of keys) {
            const o = oldObj[k];
            const n = newObj[k];
            if (JSON.stringify(o) === JSON.stringify(n)) continue;
            rows += `
                <tr>
                    <td class="text-muted small">${escapeHtml(k)}</td>
                    <td class="small text-danger" style="text-decoration:line-through;">${escapeHtml(formatDiffValue(o))}</td>
                    <td class="text-muted">→</td>
                    <td class="small text-success fw-semibold">${escapeHtml(formatDiffValue(n))}</td>
                </tr>
            `;
        }
        if (!rows) return '';
        return `
            <div class="mt-2 audit-diff bg-light rounded p-2">
                <table class="table table-sm mb-0 small">
                    <tbody>${rows}</tbody>
                </table>
            </div>
        `;
    }

    function formatDiffValue(v) {
        if (v === null || v === undefined || v === '') return '∅';
        if (typeof v === 'object') return JSON.stringify(v);
        return String(v);
    }

    function getEventMeta(eventType) {
        const map = {
            'REGISTERED':            { icon: 'fa-plus-circle',    color: 'success',   label: 'Equipo registrado' },
            'ASSIGNED_TO_DEPT':      { icon: 'fa-building',       color: 'primary',   label: 'Asignado al departamento' },
            'ASSIGNED_TO_USER':      { icon: 'fa-user-check',     color: 'primary',   label: 'Asignado a usuario' },
            'REASSIGNED':            { icon: 'fa-exchange-alt',   color: 'info',      label: 'Reasignado' },
            'UNASSIGNED':            { icon: 'fa-user-times',     color: 'warning',   label: 'Liberado' },
            'TRANSFERRED':           { icon: 'fa-truck',          color: 'info',      label: 'Transferido a otro depto' },
            'LOCATION_CHANGED':      { icon: 'fa-map-marker-alt', color: 'info',      label: 'Ubicación actualizada' },
            'STATUS_CHANGED':        { icon: 'fa-flag',           color: 'warning',   label: 'Estado modificado' },
            'SPECS_UPDATED':         { icon: 'fa-cog',            color: 'secondary', label: 'Especificaciones actualizadas' },
            'MAINTENANCE_SCHEDULED': { icon: 'fa-calendar-check', color: 'info',      label: 'Mantenimiento programado' },
            'MAINTENANCE_COMPLETED': { icon: 'fa-wrench',         color: 'success',   label: 'Mantenimiento completado' },
            'DEACTIVATED':           { icon: 'fa-trash',          color: 'danger',    label: 'Dado de baja' },
            'REACTIVATED':           { icon: 'fa-undo',           color: 'success',   label: 'Reactivado' },
            'CAMPAIGN_ASSIGNED':     { icon: 'fa-clipboard-list', color: 'primary',   label: 'Asignado a campaña' },
            'CAMPAIGN_UNASSIGNED':   { icon: 'fa-clipboard',      color: 'warning',   label: 'Desvinculado de campaña' },
            'CAMPAIGN_VALIDATED':    { icon: 'fa-lock',           color: 'success',   label: 'Validado por jefe de depto' },
            'ITEM_UNLOCKED':         { icon: 'fa-unlock',         color: 'warning',   label: 'Desbloqueado por admin' },
            'VERIFIED':              { icon: 'fa-check-double',   color: 'success',   label: 'Verificación física' },
            'GROUP_ASSIGNED':        { icon: 'fa-door-open',      color: 'info',      label: 'Asignado a grupo/salón' },
            'GROUP_UNASSIGNED':      { icon: 'fa-door-closed',    color: 'warning',   label: 'Removido del grupo' },
            'VERSION_LINKED':        { icon: 'fa-link',           color: 'info',      label: 'Vinculado a versión anterior' },
            'VERSION_UNLINKED':      { icon: 'fa-unlink',         color: 'secondary', label: 'Desvinculado de versión' },
        };
        return map[eventType] || { icon: 'fa-circle', color: 'secondary', label: eventType };
    }

    // ==================== TICKETS ====================
    async function loadTickets() {
        try {
            const response = await fetch(`/api/help-desk/v2/inventory/items/${ITEM_ID}/tickets`, {
                headers: { 'Authorization': `Bearer ${localStorage.getItem('access_token')}` }
            });

            if (!response.ok) {
                if (response.status === 403) {
                    document.getElementById('tickets-container').innerHTML = `
                        <div class="alert alert-warning">
                            <i class="fas fa-lock"></i>
                            No tienes permisos para ver los tickets de este equipo
                        </div>
                    `;
                    return;
                }
                throw new Error('Error al cargar tickets');
            }

            const result = await response.json();
            itemTickets = result.tickets || [];

            document.getElementById('tickets-count').textContent = itemTickets.length;
            renderTickets(itemTickets);
        } catch (error) {
            console.error('Error:', error);
            const errorMessage = error.message.includes('Failed to fetch')
                ? 'No se pudo conectar con el servidor. Verifica tu conexión.'
                : 'No se pudieron cargar los tickets';
            document.getElementById('tickets-container').innerHTML = `
                <div class="alert alert-danger">
                    <i class="fas fa-exclamation-triangle"></i>
                    ${errorMessage}
                </div>
            `;
        }
    }

    function renderTickets(tickets) {
        const container = document.getElementById('tickets-container');

        if (tickets.length === 0) {
            container.innerHTML = `
                <div class="text-center text-muted py-4">
                    <i class="fas fa-ticket-alt fa-2x mb-3"></i>
                    <p class="mb-0">No hay tickets relacionados con este equipo</p>
                    <a href="/help-desk/user/create?item=${ITEM_ID}" class="btn btn-sm btn-primary mt-3">
                        <i class="fas fa-plus"></i> Crear Primer Ticket
                    </a>
                </div>
            `;
            return;
        }

        let html = '<div class="list-group">';
        tickets.forEach(ticket => {
            const statusBadge = getTicketStatusBadge(ticket.status);
            const priorityBadge = getTicketPriorityBadge(ticket.priority);
            html += `
                <a href="/help-desk/user/tickets/${Number(ticket.id)}" class="list-group-item list-group-item-action">
                    <div class="d-flex justify-content-between align-items-start">
                        <div>
                            <strong>${escapeHtml(ticket.ticket_number)}</strong> - ${escapeHtml(ticket.title)}
                            <br>
                            <small class="text-muted">${formatDateTime(ticket.created_at)}</small>
                        </div>
                        <div class="text-end">
                            <span class="badge text-bg-${statusBadge.color}">${escapeHtml(statusBadge.text)}</span>
                            <span class="badge text-bg-${priorityBadge.color}">${escapeHtml(priorityBadge.text)}</span>
                        </div>
                    </div>
                </a>
            `;
        });
        html += '</div>';
        container.innerHTML = html;
    }

    // ==================== MODALES Y ACCIONES ====================
    function openEditModal() {
        document.getElementById('edit-brand').value = currentItem.brand || '';
        document.getElementById('edit-model').value = currentItem.model || '';
        document.getElementById('edit-supplier-serial').value = currentItem.supplier_serial || '';
        document.getElementById('edit-itcj-serial').value = currentItem.itcj_serial || '';
        document.getElementById('edit-id-tecnm').value = currentItem.id_tecnm || '';
        document.getElementById('edit-location').value = currentItem.location_detail || '';
        document.getElementById('edit-warranty').value = currentItem.warranty_expiration || '';
        document.getElementById('edit-maintenance-freq').value = currentItem.maintenance_frequency_days || '';
        document.getElementById('edit-notes').value = currentItem.notes || '';
        modalShow('editBasicInfoModal');
    }

    async function handleEditBasic(e) {
        e.preventDefault();

        const formData = {
            brand: document.getElementById('edit-brand').value.trim() || null,
            model: document.getElementById('edit-model').value.trim() || null,
            supplier_serial: document.getElementById('edit-supplier-serial').value.trim() || null,
            itcj_serial: document.getElementById('edit-itcj-serial').value.trim() || null,
            id_tecnm: document.getElementById('edit-id-tecnm').value.trim() || null,
            location_detail: document.getElementById('edit-location').value.trim() || null,
            warranty_expiration: document.getElementById('edit-warranty').value || null,
            maintenance_frequency_days: parseInt(document.getElementById('edit-maintenance-freq').value) || null,
            notes: document.getElementById('edit-notes').value.trim() || null
        };

        try {
            const response = await fetch(`/api/help-desk/v2/inventory/items/${ITEM_ID}`, {
                method: 'PATCH',
                headers: {
                    'Authorization': `Bearer ${localStorage.getItem('access_token')}`,
                    'Content-Type': 'application/json'
                },
                body: JSON.stringify(formData)
            });

            if (!response.ok) {
                const error = await response.json();
                throw new Error(HelpdeskUtils.errorMessage(error, 'Error al actualizar'));
            }

            modalHide('editBasicInfoModal');
            showSuccess('Información actualizada correctamente');
            loadItemDetail();
        } catch (error) {
            console.error('Error:', error);
            showError(error.message);
        }
    }

    async function openAssignModal() {
        try {
            const response = await fetch(`/api/core/v2/departments/${currentItem.department_id}/users`, {
                headers: { 'Authorization': `Bearer ${localStorage.getItem('access_token')}` }
            });

            if (!response.ok) throw new Error('Error al cargar usuarios');

            const result = await response.json();
            departmentUsers = result.data.users || [];

            const select = document.getElementById('assign-user-select');
            select.innerHTML = '<option value="">Seleccionar usuario...</option>';
            departmentUsers.forEach(user => {
                const option = document.createElement('option');
                option.value = user.id;
                option.textContent = `${user.full_name} (${user.email})`;
                select.appendChild(option);
            });

            modalShow('assignUserModal');
        } catch (error) {
            console.error('Error:', error);
            showError('No se pudieron cargar los usuarios');
        }
    }

    async function handleAssignUser(e) {
        e.preventDefault();

        const userId = document.getElementById('assign-user-select').value;
        const location = document.getElementById('assign-location').value.trim();
        const notes = document.getElementById('assign-notes').value.trim();

        if (!userId) { showError('Debe seleccionar un usuario'); return; }

        try {
            const response = await fetch('/api/help-desk/v2/inventory/assignments/assign', {
                method: 'POST',
                headers: {
                    'Authorization': `Bearer ${localStorage.getItem('access_token')}`,
                    'Content-Type': 'application/json'
                },
                body: JSON.stringify({
                    item_id: ITEM_ID,
                    user_id: parseInt(userId),
                    location: location || null,
                    notes: notes || null
                })
            });

            if (!response.ok) {
                const error = await response.json();
                throw new Error(HelpdeskUtils.errorMessage(error, 'Error al asignar'));
            }

            modalHide('assignUserModal');
            showSuccess('Equipo asignado correctamente');
            loadItemDetail();
        } catch (error) {
            console.error('Error:', error);
            showError(error.message);
        }
    }

    async function unassignUser() {
        if (!await HelpdeskUtils.confirmDialog('Liberar equipo', '¿Está seguro de liberar este equipo? Volverá a ser global del departamento.')) return;

        try {
            const response = await fetch('/api/help-desk/v2/inventory/assignments/unassign', {
                method: 'POST',
                headers: {
                    'Authorization': `Bearer ${localStorage.getItem('access_token')}`,
                    'Content-Type': 'application/json'
                },
                body: JSON.stringify({ item_id: ITEM_ID, notes: 'Equipo liberado desde vista de detalle' })
            });

            if (!response.ok) {
                const error = await response.json();
                throw new Error(HelpdeskUtils.errorMessage(error, 'Error al liberar'));
            }

            showSuccess('Equipo liberado correctamente');
            loadItemDetail();
        } catch (error) {
            console.error('Error:', error);
            showError(error.message);
        }
    }

    function openChangeStatusModal() {
        document.getElementById('new-status').value = '';
        document.getElementById('status-notes').value = '';
        modalShow('changeStatusModal');
    }

    async function handleChangeStatus(e) {
        e.preventDefault();

        const newStatus = document.getElementById('new-status').value;
        const notes = document.getElementById('status-notes').value.trim();

        if (!newStatus || !notes) { showError('Complete todos los campos'); return; }

        try {
            const response = await fetch(`/api/help-desk/v2/inventory/items/${ITEM_ID}/status`, {
                method: 'POST',
                headers: {
                    'Authorization': `Bearer ${localStorage.getItem('access_token')}`,
                    'Content-Type': 'application/json'
                },
                body: JSON.stringify({ status: newStatus, notes })
            });

            if (!response.ok) {
                const error = await response.json();
                throw new Error(HelpdeskUtils.errorMessage(error, 'Error al cambiar estado'));
            }

            modalHide('changeStatusModal');
            showSuccess('Estado actualizado correctamente');
            loadItemDetail();
        } catch (error) {
            console.error('Error:', error);
            showError(error.message);
        }
    }

    function openDeactivateModal() {
        window.HelpdeskPage.navigate(`/help-desk/inventory/retirement-requests/create?item_id=${ITEM_ID}`);
    }

    async function handleDeactivate(e) {
        e.preventDefault();

        const reason = document.getElementById('deactivation-reason').value.trim();

        if (reason.length < 10) { showError('La razón debe tener al menos 10 caracteres'); return; }

        try {
            const response = await fetch(`/api/help-desk/v2/inventory/items/${ITEM_ID}/deactivate`, {
                method: 'POST',
                headers: {
                    'Authorization': `Bearer ${localStorage.getItem('access_token')}`,
                    'Content-Type': 'application/json'
                },
                body: JSON.stringify({ reason })
            });

            if (!response.ok) {
                const error = await response.json();
                throw new Error(HelpdeskUtils.errorMessage(error, 'Error al dar de baja'));
            }

            modalHide('deactivateModal');
            showSuccess('Equipo dado de baja correctamente');
            setTimeout(() => { window.HelpdeskPage.navigate('/help-desk/inventory/items'); }, 2000);
        } catch (error) {
            console.error('Error:', error);
            showError(error.message);
        }
    }

    // ==================== VERSIONADO DE ITEMS ====================
    async function loadVersionChain() {
        const container = document.getElementById('versions-container');
        if (!container) return;

        try {
            const res = await fetch(`/api/help-desk/v2/inventory/items/${ITEM_ID}/version-chain`, {
                headers: { 'Authorization': `Bearer ${localStorage.getItem('access_token')}` },
            });
            const data = await res.json();
            if (!data.success) throw new Error(HelpdeskUtils.errorMessage(data, 'Error'));
            renderVersionChain(data.data);
        } catch (err) {
            container.innerHTML = `<div class="alert alert-danger small">${escapeHtml(err.message)}</div>`;
        }
    }

    function renderVersionChain(chain) {
        const container = document.getElementById('versions-container');
        const canLink = CAN_EDIT;

        const currentNode = chain.find(n => n.is_current);
        if (currentNode) {
            const versionBadge = document.getElementById('version-badge-placeholder');
            if (versionBadge) {
                versionBadge.innerHTML = currentNode.is_latest
                    ? '<span class="badge bg-success text-white ms-2"><i class="fas fa-check-circle"></i> Versión más reciente</span>'
                    : `<span class="badge bg-secondary text-white ms-2"><i class="fas fa-history"></i> Reemplazado</span>`;
            }
        }

        let html = '';

        if (chain.length === 1 && currentNode?.is_latest) {
            html += `
                <div class="text-muted small py-2">
                    <i class="fas fa-info-circle"></i> Este equipo no tiene versiones anteriores ni posteriores registradas.
                </div>`;
        } else {
            html += '<div class="d-flex align-items-center flex-wrap gap-2 mb-3">';
            chain.forEach((node, idx) => {
                const isCurrent = node.is_current;
                const isActive = node.is_active;
                const year = node.registered_at ? new Date(node.registered_at).getFullYear() : '—';

                html += `
                <div class="version-node ${isCurrent ? 'version-node--current' : ''} ${!isActive ? 'version-node--inactive' : ''}">
                    <a href="/help-desk/inventory/items/${Number(node.id)}" ${isCurrent ? 'class="fw-bold"' : 'class="text-muted"'}>
                        <i class="fas fa-${isActive ? 'desktop' : 'archive'} me-1"></i>
                        ${escapeHtml(node.inventory_number)}
                    </a>
                    <div class="small text-muted">${escapeHtml(node.brand || '')} ${escapeHtml(node.model || '')}</div>
                    <div class="small text-muted">${year}</div>
                    ${isCurrent ? '<span class="badge bg-primary mt-1">Este equipo</span>' : ''}
                    ${node.is_latest && !isCurrent ? '<span class="badge bg-success mt-1">Más reciente</span>' : ''}
                    ${!isActive ? '<span class="badge bg-secondary mt-1">Dado de baja</span>' : ''}
                </div>`;

                if (idx < chain.length - 1) {
                    html += '<i class="fas fa-arrow-right text-muted mx-1"></i>';
                }
            });
            html += '</div>';
        }

        if (canLink) {
            const hasPredecessor = currentNode && !chain[0]?.is_current;
            html += `<div class="mt-2 d-flex gap-2 flex-wrap">`;
            html += `
                <button class="btn btn-sm btn-outline-secondary" onclick="openLinkPredecessorModal()">
                    <i class="fas fa-link"></i> Vincular como sucesor de otro equipo
                </button>`;
            if (hasPredecessor || (currentNode && chain.length > 1 && chain[0]?.is_current === false)) {
                html += `
                <button class="btn btn-sm btn-outline-danger" onclick="unlinkPredecessor()">
                    <i class="fas fa-unlink"></i> Desvincular predecesor
                </button>`;
            }
            html += `</div>`;
        }

        container.innerHTML = html;
    }

    function openLinkPredecessorModal() {
        selectedPredecessorId = null;
        document.getElementById('predecessor-search-input').value = '';
        document.getElementById('predecessor-search-results').innerHTML =
            '<div class="text-center text-muted small py-3"><i class="fas fa-search"></i> Escribe para buscar</div>';
        document.getElementById('btn-confirm-predecessor').disabled = true;
        modalShow('linkPredecessorModal');
    }

    async function searchPredecessorItems(search) {
        const results = document.getElementById('predecessor-search-results');
        if (!search) {
            results.innerHTML = '<div class="text-center text-muted small py-3"><i class="fas fa-search"></i> Escribe para buscar</div>';
            return;
        }
        results.innerHTML = '<div class="text-center py-3"><i class="fas fa-spinner fa-spin text-primary"></i></div>';

        const params = new URLSearchParams({ search, per_page: 20 });
        if (currentItem?.department_id) params.set('department_id', currentItem.department_id);

        try {
            const res = await fetch(`/api/help-desk/v2/inventory/items?${params}`, {
                headers: { 'Authorization': `Bearer ${localStorage.getItem('access_token')}` },
            });
            const data = await res.json();
            const items = (data.data || []).filter(i => i.id !== ITEM_ID);

            if (items.length === 0) {
                results.innerHTML = '<div class="text-center text-muted small py-3">Sin resultados</div>';
                return;
            }

            results.innerHTML = items.map(i => `
                <div class="list-group-item list-group-item-action py-2 px-3 predecessor-option"
                     style="cursor:pointer;" data-id="${Number(i.id)}"
                     onclick="selectPredecessor(${Number(i.id)}, this)">
                    <strong>${escapeHtml(i.inventory_number)}</strong>
                    <span class="text-muted small ms-1">${escapeHtml(i.brand || '')} ${escapeHtml(i.model || '')}</span>
                    ${i.is_latest_version ? '' : '<span class="badge bg-warning text-dark ms-1">Ya tiene sucesor</span>'}
                    ${!i.is_active ? '<span class="badge bg-secondary ms-1">Dado de baja</span>' : ''}
                </div>`).join('');
        } catch (err) {
            results.innerHTML = `<div class="text-center text-danger small py-3">${escapeHtml(err.message)}</div>`;
        }
    }

    function selectPredecessor(itemId, el) {
        document.querySelectorAll('.predecessor-option').forEach(e => e.classList.remove('active'));
        el.classList.add('active');
        selectedPredecessorId = itemId;
        document.getElementById('btn-confirm-predecessor').disabled = false;
    }

    async function confirmLinkPredecessor() {
        if (!selectedPredecessorId) return;
        const btn = document.getElementById('btn-confirm-predecessor');
        btn.disabled = true;
        btn.innerHTML = '<i class="fas fa-spinner fa-spin"></i>';

        try {
            const res = await fetch(`/api/help-desk/v2/inventory/items/${ITEM_ID}/set-predecessor`, {
                method: 'POST',
                headers: {
                    'Authorization': `Bearer ${localStorage.getItem('access_token')}`,
                    'Content-Type': 'application/json',
                },
                body: JSON.stringify({ predecessor_item_id: selectedPredecessorId }),
            });
            const data = await res.json();
            if (!res.ok) throw new Error(HelpdeskUtils.errorMessage(data, 'Error al vincular'));

            modalHide('linkPredecessorModal');
            showSuccess('Equipo vinculado correctamente');
            loadItemDetail();
        } catch (err) {
            showError(err.message);
            btn.disabled = false;
            btn.innerHTML = '<i class="fas fa-link"></i> Vincular';
        }
    }

    async function unlinkPredecessor() {
        if (!await HelpdeskUtils.confirmDialog(
            'Desvincular predecesor',
            '¿Deseas eliminar la relación con el equipo predecesor?',
            'Desvincular'
        )) return;

        try {
            const res = await fetch(`/api/help-desk/v2/inventory/items/${ITEM_ID}/predecessor`, {
                method: 'DELETE',
                headers: { 'Authorization': `Bearer ${localStorage.getItem('access_token')}` },
            });
            const data = await res.json();
            if (!res.ok) throw new Error(HelpdeskUtils.errorMessage(data, 'Error al desvincular'));
            showSuccess('Predecesor desvinculado');
            loadItemDetail();
        } catch (err) {
            showError(err.message);
        }
    }

    // ==================== CAMPO BLOQUEADO (ADMIN) ====================
    function openEditLockedField(field, label, currentVal) {
        document.getElementById('locked-field-name').value = field;
        document.getElementById('locked-field-label').textContent = label;
        document.getElementById('locked-field-value').value = currentVal;
        document.getElementById('locked-field-justification').value = '';
        modalShow('editLockedFieldModal');
    }

    async function handleEditLockedField(e) {
        e.preventDefault();

        const field = document.getElementById('locked-field-name').value;
        const newValue = document.getElementById('locked-field-value').value.trim();
        const justification = document.getElementById('locked-field-justification').value.trim();

        if (justification.length < 10) { showError('La justificación debe tener al menos 10 caracteres'); return; }

        try {
            const response = await fetch(`/api/help-desk/v2/inventory/items/${ITEM_ID}`, {
                method: 'PATCH',
                headers: {
                    'Authorization': `Bearer ${localStorage.getItem('access_token')}`,
                    'Content-Type': 'application/json',
                },
                body: JSON.stringify({ [field]: newValue || null, _justification: justification }),
            });

            const result = await response.json();
            if (!response.ok) throw new Error(HelpdeskUtils.errorMessage(result, 'Error al actualizar'));

            modalHide('editLockedFieldModal');
            showSuccess('Campo actualizado. El cambio quedó registrado en el historial.');
            loadItemDetail();
        } catch (error) {
            console.error('Error:', error);
            showError(error.message);
        }
    }

    // ==================== DESBLOQUEAR EQUIPO (ADMIN) ====================
    function openUnlockModal() {
        document.getElementById('unlock-justification').value = '';
        modalShow('unlockItemModal');
    }

    async function handleUnlockItem(e) {
        e.preventDefault();

        const justification = document.getElementById('unlock-justification').value.trim();
        if (justification.length < 10) { showError('La justificación debe tener al menos 10 caracteres'); return; }

        if (!currentItem || !currentItem.locked_campaign_id) {
            showError('No se encontró la campaña que bloqueó este equipo');
            return;
        }

        const submitBtn = e.target.querySelector('[type="submit"]');
        submitBtn.disabled = true;
        submitBtn.innerHTML = '<i class="fas fa-spinner fa-spin"></i> Desbloqueando...';

        try {
            const response = await fetch(
                `/api/help-desk/v2/inventory/campaigns/${currentItem.locked_campaign_id}/items/${ITEM_ID}/unlock`,
                {
                    method: 'POST',
                    headers: {
                        'Authorization': `Bearer ${localStorage.getItem('access_token')}`,
                        'Content-Type': 'application/json',
                    },
                    body: JSON.stringify({ justification }),
                }
            );

            const result = await response.json();
            if (!response.ok) throw new Error(HelpdeskUtils.errorMessage(result, 'Error al desbloquear'));

            modalHide('unlockItemModal');
            showSuccess('Equipo desbloqueado. El cambio quedó registrado en el historial.');
            loadItemDetail();
        } catch (error) {
            console.error('Error:', error);
            showError(error.message);
            submitBtn.disabled = false;
            submitBtn.innerHTML = '<i class="fas fa-lock-open"></i> Desbloquear';
        }
    }

    // ==================== ESPECIFICACIONES ====================
    function openEditSpecsModal() {
        const specTemplate = currentItem.category?.spec_template;
        const currentSpecs = currentItem.specifications || {};
        const container = document.getElementById('specs-form-container');

        if (!specTemplate || Object.keys(specTemplate).length === 0) {
            container.innerHTML = `
                <div class="alert alert-info">
                    <i class="fas fa-info-circle"></i>
                    Esta categoría no tiene un template de especificaciones definido.
                </div>
            `;
            modalShow('editSpecsModal');
            return;
        }

        let html = '<div class="row">';
        Object.entries(specTemplate).forEach(([key, fieldDef]) => {
            const label = escapeHtml(fieldDef.label || formatSpecLabel(key));
            const k = escapeHtml(key);
            const required = fieldDef.required ? 'required' : '';
            const requiredMark = fieldDef.required ? ' <span class="text-danger">*</span>' : '';
            const currentValue = currentSpecs[key];

            html += `<div class="col-md-6 mb-3"><div class="form-group">`;
            html += `<label>${label}${requiredMark}</label>`;

            if (fieldDef.type === 'select') {
                html += `<select class="form-control" name="${k}" id="spec-${k}" ${required}>`;
                html += `<option value="">Seleccionar...</option>`;
                (fieldDef.options || []).forEach(opt => {
                    const selected = currentValue === opt ? 'selected' : '';
                    html += `<option value="${escapeHtml(opt)}" ${selected}>${escapeHtml(opt)}</option>`;
                });
                html += `</select>`;
            } else if (fieldDef.type === 'boolean') {
                const checked = currentValue === true ? 'checked' : '';
                html += `
                    <div class="mt-2">
                        <div class="form-check">
                            <input type="checkbox" class="form-check-input" name="${k}" id="spec-${k}" ${checked}>
                            <label class="form-check-label" for="spec-${k}">Sí</label>
                        </div>
                    </div>
                `;
            } else if (fieldDef.type === 'number') {
                const val = currentValue !== undefined && currentValue !== null ? currentValue : '';
                html += `<input type="number" class="form-control" name="${k}" id="spec-${k}" value="${escapeHtml(val)}" ${required} min="0" step="any">`;
            } else {
                const val = currentValue !== undefined && currentValue !== null ? escapeHtml(String(currentValue)) : '';
                html += `<input type="text" class="form-control" name="${k}" id="spec-${k}" value="${val}" ${required}>`;
            }

            html += `</div></div>`;
        });

        html += '</div>';
        container.innerHTML = html;
        modalShow('editSpecsModal');
    }

    async function handleEditSpecs(e) {
        e.preventDefault();

        const specTemplate = currentItem.category?.spec_template;
        if (!specTemplate || Object.keys(specTemplate).length === 0) {
            modalHide('editSpecsModal');
            return;
        }

        const specifications = {};
        Object.entries(specTemplate).forEach(([key, fieldDef]) => {
            const el = document.getElementById(`spec-${key}`);
            if (!el) return;

            if (fieldDef.type === 'boolean') {
                specifications[key] = el.checked;
            } else if (fieldDef.type === 'number') {
                const val = el.value.trim();
                if (val !== '') specifications[key] = parseFloat(val);
            } else {
                const val = el.value.trim();
                if (val !== '') specifications[key] = val;
            }
        });

        try {
            const response = await fetch(`/api/help-desk/v2/inventory/items/${ITEM_ID}`, {
                method: 'PATCH',
                headers: {
                    'Authorization': `Bearer ${localStorage.getItem('access_token')}`,
                    'Content-Type': 'application/json'
                },
                body: JSON.stringify({ specifications })
            });

            if (!response.ok) {
                const error = await response.json();
                throw new Error(HelpdeskUtils.errorMessage(error, 'Error al actualizar especificaciones'));
            }

            modalHide('editSpecsModal');
            showSuccess('Especificaciones actualizadas correctamente');
            loadItemDetail();
        } catch (error) {
            console.error('Error:', error);
            showError(error.message);
        }
    }

    // ==================== HELPERS ====================
    function getStatusInfo(status) {
        const statuses = {
            'ACTIVE':      { text: 'Activo',           color: 'success' },
            'MAINTENANCE': { text: 'En Mantenimiento', color: 'warning' },
            'DAMAGED':     { text: 'Dañado',           color: 'danger' },
            'RETIRED':     { text: 'Retirado',         color: 'secondary' },
            'LOST':        { text: 'Extraviado',       color: 'dark' }
        };
        return statuses[status] || { text: status, color: 'secondary' };
    }

    function getTicketStatusBadge(status) {
        const badges = {
            'PENDING':          { color: 'warning',   text: 'Pendiente' },
            'ASSIGNED':         { color: 'info',      text: 'Asignado' },
            'IN_PROGRESS':      { color: 'primary',   text: 'En Progreso' },
            'RESOLVED_SUCCESS': { color: 'success',   text: 'Resuelto' },
            'CLOSED':           { color: 'secondary', text: 'Cerrado' }
        };
        return badges[status] || { color: 'secondary', text: status };
    }

    function getTicketPriorityBadge(priority) {
        const badges = {
            'URGENTE': { color: 'danger',    text: 'Urgente' },
            'ALTA':    { color: 'warning',   text: 'Alta' },
            'MEDIA':   { color: 'info',      text: 'Media' },
            'BAJA':    { color: 'secondary', text: 'Baja' }
        };
        return badges[priority] || { color: 'secondary', text: priority };
    }

    function formatDate(dateStr) {
        if (!dateStr) return 'N/A';
        return new Date(dateStr).toLocaleDateString('es-MX', { day: '2-digit', month: 'long', year: 'numeric' });
    }

    function formatDateTime(dateStr) {
        if (!dateStr) return 'N/A';
        return new Date(dateStr).toLocaleString('es-MX', {
            day: '2-digit', month: 'short', year: 'numeric',
            hour: '2-digit', minute: '2-digit'
        });
    }

    function formatSpecLabel(key) {
        return key.replace(/_/g, ' ').replace(/\b\w/g, l => l.toUpperCase());
    }

    function formatSpecValue(value) {
        if (typeof value === 'boolean') {
            return value ? '<i class="fas fa-check text-success"></i> Sí' : '<i class="fas fa-times text-danger"></i> No';
        }
        return escapeHtml(String(value));
    }

    function escapeHtml(text) {
        return HelpdeskUtils.escapeHtml(text);
    }

    function hideLoading() {
        document.getElementById('loading-state').style.display = 'none';
    }

    function showForbidden() {
        document.getElementById('loading-state').innerHTML = `
            <div class="text-center py-5">
                <i class="fas fa-lock fa-4x text-danger mb-4"></i>
                <h3>Acceso Denegado</h3>
                <p class="text-muted">No tienes permisos para ver la información de este equipo</p>
                <div id="backButtonContainer-forbidden" class="mt-3">
                    <button onclick="window.history.back()" class="btn btn-secondary">
                        <i class="fas fa-arrow-left"></i> Volver
                    </button>
                </div>
                <a href="/help-desk/inventory/items" class="btn btn-primary mt-3">
                    <i class="fas fa-list"></i> Ver Inventario
                </a>
            </div>
        `;
    }

    function showNotFound() {
        document.getElementById('loading-state').innerHTML = `
            <div class="text-center py-5">
                <i class="fas fa-exclamation-triangle fa-4x text-warning mb-4"></i>
                <h3>Equipo No Encontrado</h3>
                <p class="text-muted">El equipo solicitado no existe o no tiene permiso para verlo</p>
                <a href="/help-desk/inventory/items" class="btn btn-primary mt-3">
                    <i class="fas fa-arrow-left"></i> Volver a Inventario
                </a>
            </div>
        `;
    }

    function showSuccess(message) { HelpdeskUtils.showToast(message, 'success'); }
    function showError(message) { HelpdeskUtils.showToast(message, 'error'); }

    // Exponer funciones usadas en onclick generado dinámicamente
    window.openEditModal = openEditModal;
    window.openChangeStatusModal = openChangeStatusModal;
    window.unassignUser = unassignUser;
    window.openAssignModal = openAssignModal;
    window.openDeactivateModal = openDeactivateModal;
    window.openUnlockModal = openUnlockModal;
    window.openEditLockedField = openEditLockedField;
    window.openLinkPredecessorModal = openLinkPredecessorModal;
    window.unlinkPredecessor = unlinkPredecessor;
    window.selectPredecessor = selectPredecessor;
    window.openEditSpecsModal = openEditSpecsModal;

    window.HelpdeskPage.page('inventory_items_item_detail', { init, destroy });

})();
