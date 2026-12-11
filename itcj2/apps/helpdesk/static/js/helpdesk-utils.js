// itcj/apps/helpdesk/static/js/helpdesk-utils.js

/**
 * HelpDesk Utilities - Funciones compartidas para toda la app
 * Módulo IIFE: expone SOLO window.HelpdeskUtils — ninguna función interna es global.
 */
(function () {
    'use strict';

// ==================== SEGURIDAD / ERRORES ====================
// Escapa texto para meterlo en HTML (contenido o atributo con comillas dobles o simples).
// Para un argumento de texto dentro de onclick="fn(...)": escapeHtml(JSON.stringify(valor)).
function escapeHtml(str) {
    if (str === null || str === undefined) return '';
    return String(str)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

// Mensaje legible de una respuesta de error de la API. Formas reales:
// {"error": "<texto>", "status": N} · {"error": {"error": "<código>", "message": "<texto>"}, ...}
// · 422 {"error": "validation_error", "detail": [{msg, ...}]} · {"message": "<texto>"}.
function errorMessage(data, fallback = 'Error desconocido') {
    if (typeof data === 'string') return data || fallback;
    if (!data || typeof data !== 'object') return fallback;
    if (Array.isArray(data.detail)) {
        return data.detail
            .map(e => (e && typeof e === 'object' && e.msg) ? e.msg : String(e))
            .join('; ') || fallback;
    }
    const val = data.message || data.error || data.detail;
    if (typeof val === 'string') return (val && val !== 'internal_error') ? val : fallback;
    if (val && typeof val === 'object') return errorMessage(val, fallback);
    return fallback;
}

// ==================== API CLIENT ====================
class HelpdeskAPI {
    constructor() {
        this.baseURL = '/api/help-desk/v2';
    }

    async request(endpoint, options = {}) {
        const url = `${this.baseURL}${endpoint}`;
        const config = {
            headers: {
                'Content-Type': 'application/json',
                ...options.headers
            },
            ...options,
        };

        try {
            const response = await fetch(url, config);
            const data = await response.json();

            if (!response.ok) {
                throw new Error(errorMessage(data, `HTTP ${response.status}`));
            }

            return data;
        } catch (error) {
            console.error('API Error:', error);
            throw error;
        }
    }

    // Tickets
    async getTickets(filters = {}) {
        const params = new URLSearchParams(filters);
        return this.request(`/tickets/?${params}`);
    }

    async getTicket(ticketId) {
        return this.request(`/tickets/${ticketId}`);
    }

    async createTicket(data) {
        return this.request('/tickets/', {
            method: 'POST',
            body: JSON.stringify(data)
        });
    }

    async startTicket(ticketId) {
        return this.request(`/tickets/${ticketId}/start`, { method: 'POST' });
    }

    async resolveTicket(ticketId, data) {
        return this.request(`/tickets/${ticketId}/resolve`, {
            method: 'POST',
            body: JSON.stringify(data)
        });
    }

    async rateTicket(ticketId, data) {
        return this.request(`/tickets/${ticketId}/rate`, {
            method: 'POST',
            body: JSON.stringify(data)
        });
    }

    async cancelTicket(ticketId, reason) {
        return this.request(`/tickets/${ticketId}/cancel`, {
            method: 'POST',
            body: JSON.stringify({ reason })
        });
    }

    // Comments
    async getComments(ticketId) {
        return this.request(`/tickets/${ticketId}/comments`);
    }

    async markCommentsRead(ticketId) {
        return this.request(`/tickets/${ticketId}/comments/read`, { method: 'POST' });
    }

    async markAllCommentsRead() {
        return this.request('/comments/inbox/read', { method: 'POST' });
    }

    async addComment(ticketId, content, isInternal = false) {
        return this.request(`/tickets/${ticketId}/comments`, {
            method: 'POST',
            body: JSON.stringify({ content, is_internal: isInternal })
        });
    }

    // Categories
    async getCategories(area = null) {
        const params = area ? `?area=${area}` : '';
        return this.request(`/categories${params}`);
    }

    // Assignments
    async assignTicket(ticketId, assignedToUserId, assignedToTeam, reason) {
        return this.request('/assignments', {
            method: 'POST',
            body: JSON.stringify({
                ticket_id: ticketId,
                assigned_to_user_id: assignedToUserId,
                assigned_to_team: assignedToTeam,
                reason
            })
        });
    }

    async selfAssignTicket(ticketId) {
        return this.request(`/assignments/${ticketId}/self-assign`, { method: 'POST' });
    }

    async getTeamTickets(teamName) {
        return this.request(`/assignments/team/${teamName}`);
    }

    // Attachments
    async getAttachments(ticketId) {
        return this.request(`/attachments/ticket/${ticketId}`);
    }

    async getAttachmentsByType(ticketId, type) {
        return this.request(`/attachments/ticket/${ticketId}?type=${type}`);
    }

    async uploadFile(ticketId, file, attachmentType = 'ticket', commentId = null) {
        const formData = new FormData();
        formData.append('file', file);
        formData.append('attachment_type', attachmentType);
        if (commentId) formData.append('comment_id', commentId);

        const url = `${this.baseURL}/attachments/ticket/${ticketId}`;
        const response = await fetch(url, { method: 'POST', body: formData });
        const data = await response.json();
        if (!response.ok) throw new Error(errorMessage(data, `HTTP ${response.status}`));
        return data;
    }

    async deleteAttachment(attachmentId) {
        return this.request(`/attachments/${attachmentId}`, { method: 'DELETE' });
    }

    async addCommentWithFiles(ticketId, content, files, isInternal = false) {
        const formData = new FormData();
        formData.append('content', content);
        formData.append('is_internal', isInternal);
        for (const file of files) {
            formData.append('files', file);
        }

        const url = `${this.baseURL}/tickets/${ticketId}/comments`;
        const response = await fetch(url, { method: 'POST', body: formData });
        const data = await response.json();
        if (!response.ok) throw new Error(errorMessage(data, `HTTP ${response.status}`));
        return data;
    }

    // Statistics
    async getDepartmentStats(departmentId) {
        return this.request(`/stats/department/${departmentId}`);
    }

    async getTechnicianStats() {
        return this.request('/stats/technician');
    }

    async getGlobalStats(filters = {}) {
        const params = new URLSearchParams(filters);
        return this.request(`/stats/global?${params}`);
    }
}

// Instancia interna del módulo
const api = new HelpdeskAPI();


// ==================== TOAST NOTIFICATIONS ====================
function showToast(message, type = 'success') {
    const container = document.getElementById('toastContainer');
    if (!container) return;

    const toastId = `toast-${Date.now()}`;
    const bgClass = {
        success: 'bg-success',
        error: 'bg-danger',
        warning: 'bg-warning',
        info: 'bg-info'
    }[type] || 'bg-primary';

    const icon = {
        success: 'fa-check-circle',
        error: 'fa-exclamation-circle',
        warning: 'fa-exclamation-triangle',
        info: 'fa-info-circle'
    }[type] || 'fa-bell';

    // Para warning usamos texto oscuro, para el resto texto blanco
    const textClass = type === 'warning' ? 'text-dark' : 'text-white';
    const btnCloseClass = type === 'warning' ? '' : 'btn-close-white';

    const toast = document.createElement('div');
    toast.id = toastId;
    toast.className = `toast align-items-center ${textClass} ${bgClass} border-0`;
    toast.setAttribute('role', 'alert');
    toast.innerHTML = `
        <div class="d-flex align-items-center">
            <div class="toast-body flex-grow-1 d-flex align-items-center gap-2">
                <i class="fas ${icon}"></i>
                ${escapeHtml(message)}
            </div>
            <button type="button" class="btn-close ${btnCloseClass} me-1" data-bs-dismiss="toast" aria-label="Cerrar"></button>
        </div>
    `;

    container.appendChild(toast);

    const bsToast = new bootstrap.Toast(toast, { delay: 5000 });
    bsToast.show();

    toast.addEventListener('hidden.bs.toast', () => toast.remove());
}


// ==================== FORMATTING HELPERS ====================
function formatDate(dateString) {
    if (!dateString) return 'N/A';
    const date = new Date(dateString);
    return date.toLocaleDateString('es-MX', {
        year: 'numeric',
        month: 'short',
        day: 'numeric',
        hour: '2-digit',
        minute: '2-digit'
    });
}

function formatTimeAgo(dateString) {
    if (!dateString) return 'N/A';

    const date = new Date(dateString);
    const now = new Date();
    const diffMs = now - date;
    const diffMins = Math.floor(diffMs / 60000);
    const diffHours = Math.floor(diffMs / 3600000);
    const diffDays = Math.floor(diffMs / 86400000);

    if (diffMins < 1) return 'Hace un momento';
    if (diffMins < 60) return `Hace ${diffMins} min`;
    if (diffHours < 24) return `Hace ${diffHours}h`;
    if (diffDays < 7) return `Hace ${diffDays} día${diffDays > 1 ? 's' : ''}`;

    return formatDate(dateString);
}


// ==================== STATUS & PRIORITY BADGES ====================
function getStatusBadge(status) {
    const statusMap = {
        'PENDING': { class: 'bg-secondary', icon: 'fa-clock', text: 'Pendiente' },
        'ASSIGNED': { class: 'bg-info', icon: 'fa-user-check', text: 'Asignado' },
        'IN_PROGRESS': { class: 'bg-warning', icon: 'fa-cog', text: 'En Progreso' },
        'RESOLVED_SUCCESS': { class: 'bg-success', icon: 'fa-check-circle', text: 'Resuelto' },
        'RESOLVED_FAILED': { class: 'bg-danger', icon: 'fa-times-circle', text: 'No Resuelto' },
        'CLOSED': { class: 'bg-dark', icon: 'fa-lock', text: 'Cerrado' },
        'CANCELED': { class: 'bg-secondary', icon: 'fa-ban', text: 'Cancelado' }
    };

    const config = statusMap[status] || statusMap['PENDING'];
    return `<span class="badge ${config.class}">
        <i class="fas ${config.icon} me-1"></i>${config.text}
    </span>`;
}

function getPriorityBadge(priority) {
    const priorityMap = {
        'BAJA': { class: 'bg-success', icon: 'fa-arrow-down' },
        'MEDIA': { class: 'bg-warning', icon: 'fa-minus' },
        'ALTA': { class: 'bg-danger', icon: 'fa-arrow-up' },
        'URGENTE': { class: 'bg-dark', icon: 'fa-fire', pulse: true }
    };

    const config = priorityMap[priority] || priorityMap['MEDIA'];
    return `<span class="badge ${config.class} ${config.pulse ? 'priority-pulse' : ''}">
        <i class="fas ${config.icon} me-1"></i>${escapeHtml(priority)}
    </span>`;
}

function getAreaBadge(area) {
    const areaMap = {
        'DESARROLLO': { class: 'bg-primary', icon: 'fa-code', text: 'Desarrollo' },
        'SOPORTE': { class: 'bg-info', icon: 'fa-wrench', text: 'Soporte' }
    };

    const config = areaMap[area] || areaMap['SOPORTE'];
    return `<span class="badge ${config.class}">
        <i class="fas ${config.icon} me-1"></i>${config.text}
    </span>`;
}


// ==================== STAR RATING ====================
function renderStarRating(rating, size = '1x') {
    let html = '';
    for (let i = 1; i <= 5; i++) {
        const icon = i <= rating ? 'fas fa-star' : 'far fa-star';
        const color = i <= rating ? 'text-warning' : 'text-muted';
        html += `<i class="${icon} ${color} fa-${size}"></i>`;
    }
    return html;
}


// ==================== LOADING STATE ====================
function showLoading(elementId) {
    const element = document.getElementById(elementId);
    if (!element) return;

    element.innerHTML = `
        <div class="text-center py-5">
            <div class="spinner-border text-primary" role="status">
                <span class="visually-hidden">Cargando...</span>
            </div>
            <p class="text-muted mt-3">Cargando información...</p>
        </div>
    `;
}

function showEmpty(elementId, message = 'No hay tickets disponibles') {
    const element = document.getElementById(elementId);
    if (!element) return;

    element.innerHTML = `
        <div class="text-center py-5">
            <i class="fas fa-inbox fa-3x text-muted mb-3"></i>
            <p class="text-muted">${escapeHtml(message)}</p>
        </div>
    `;
}


// ==================== CONFIRMATION DIALOG ====================
// `message` acepta HTML (lo usan con <strong>, <code>...): quien lo llame escapa sus datos.
async function confirmDialog(title, message, confirmText = 'Confirmar', cancelText = 'Cancelar') {
    return new Promise((resolve) => {
        const modalId = `modal-${Date.now()}`;
        const modal = document.createElement('div');
        modal.className = 'modal fade';
        modal.id = modalId;
        modal.innerHTML = `
            <div class="modal-dialog modal-dialog-centered">
                <div class="modal-content">
                    <div class="modal-header">
                        <h5 class="modal-title">${escapeHtml(title)}</h5>
                        <button type="button" class="btn-close" data-bs-dismiss="modal"></button>
                    </div>
                    <div class="modal-body">
                        ${message}
                    </div>
                    <div class="modal-footer">
                        <button type="button" class="btn btn-secondary" data-bs-dismiss="modal">${escapeHtml(cancelText)}</button>
                        <button type="button" class="btn btn-primary" id="confirm-btn">${escapeHtml(confirmText)}</button>
                    </div>
                </div>
            </div>
        `;

        document.body.appendChild(modal);
        const bsModal = bootstrap.Modal.getOrCreateInstance(modal);
        bsModal.show();

        modal.querySelector('#confirm-btn').addEventListener('click', () => {
            bsModal.hide();
            resolve(true);
        });

        modal.addEventListener('hidden.bs.modal', () => {
            modal.remove();
            resolve(false);
        });
    });
}


// ==================== ORÍGENES DE NAVEGACIÓN ("Volver") ====================
// Registro emitido por el servidor en #hd-origins (pages/origins.py). Sustituye a
// los dos switch divergentes que tenían ticket_detail.js e item_detail.js, cuatro
// de cuyos destinos eran 404, y a la heurística de document.referrer — inservible
// bajo navegación morph, donde el referrer se queda en la última carga completa.
const ORIGIN_ALIASES = {
    secretary_dashboard: 'secretary',
    admin: 'admin_tickets_list',
    dashboard: 'my_tickets'
};
const NAV_ORIGIN_KEY = 'hd_nav_origin';

let _originsCache = null;

function getOrigins() {
    // Se re-lee tras cada morph: el <script> vive fuera de <main> pero el shell
    // completo se difea, así que la referencia vieja puede quedar huérfana.
    const el = document.getElementById('hd-origins');
    if (!el) return _originsCache || {};
    try {
        _originsCache = JSON.parse(el.textContent || '{}');
    } catch (e) {
        _originsCache = _originsCache || {};
    }
    return _originsCache;
}

function resolveOrigin(slug) {
    if (!slug) return null;
    const origins = getOrigins();
    return origins[ORIGIN_ALIASES[slug] || slug] || null;
}

/**
 * Cablea el botón "Volver" de una página de detalle.
 * Precedencia: ?from= → sessionStorage (escrito por HelpdeskPage.navigate) → default.
 * El botón SIEMPRE queda visible: con un default declarado no hay motivo para
 * esconderlo, que es lo que hacía item_detail.js en entrada directa.
 */
function initBackButton(defaultSlug) {
    const button = document.getElementById('backButton');
    if (!button) return null;
    const text = document.getElementById('backButtonText');
    const container = document.getElementById('backButtonContainer');

    const fromParam = new URLSearchParams(window.location.search).get('from');
    let origin = resolveOrigin(fromParam);
    if (!origin) {
        try { origin = resolveOrigin(sessionStorage.getItem(NAV_ORIGIN_KEY)); } catch (e) { /* storage bloqueado */ }
    }
    if (!origin) origin = resolveOrigin(defaultSlug);
    if (!origin) return null;

    button.setAttribute('href', origin.url);
    if (text) text.textContent = origin.label;
    button.style.display = '';
    if (container) container.style.display = '';
    return origin;
}

// ==================== SMART NAVIGATION ====================
function goToTicketDetail(ticketId, fromPage = null) {
    // Sin `from` explícito se toma el origen que HelpdeskPage.navigate dejó en
    // sessionStorage; antes se adivinaba desde location.pathname, que confundía
    // el dashboard de técnico con las vistas de admin.
    if (!fromPage) {
        try { fromPage = sessionStorage.getItem(NAV_ORIGIN_KEY); } catch (e) { /* storage bloqueado */ }
    }
    if (!resolveOrigin(fromPage)) fromPage = null;

    const url = fromPage ?
        `/help-desk/user/tickets/${ticketId}?from=${fromPage}` :
        `/help-desk/user/tickets/${ticketId}`;

    // Navegación morph (como la navbar) hacia el detalle. Guard defensivo porque
    // helpdesk-utils.js se carga antes que shared/base.js; en runtime siempre existe.
    if (window.HelpdeskPage && typeof window.HelpdeskPage.navigate === 'function') {
        window.HelpdeskPage.navigate(url);
    } else {
        window.location.href = url;
    }
}

function goToTicketDetailNewTab(ticketId, fromPage = null) {
    if (!fromPage) {
        try { fromPage = sessionStorage.getItem(NAV_ORIGIN_KEY); } catch (e) { /* storage bloqueado */ }
    }
    if (!resolveOrigin(fromPage)) fromPage = null;

    const url = fromPage ?
        `/help-desk/user/tickets/${ticketId}?from=${fromPage}` :
        `/help-desk/user/tickets/${ticketId}`;

    window.open(url, '_blank');
}

async function getAttachments(ticketId) {
    const response = await fetch(`/api/help-desk/v2/attachments/ticket/${ticketId}`, {
        headers: {
            'Authorization': `Bearer ${localStorage.getItem('access_token')}`
        }
    });
    if (!response.ok) throw new Error('Error al cargar attachments');
    return await response.json();
}


// ==================== COLLABORATORS RENDERING ====================
function renderCollaborators(collaborators) {
    if (!collaborators || collaborators.length === 0) {
        return '<small class="text-muted">Sin colaboradores registrados</small>';
    }

    const roleIcons = {
        'LEAD': '<i class="fas fa-star text-warning"></i>',
        'SUPERVISOR': '<i class="fas fa-user-tie text-primary"></i>',
        'COLLABORATOR': '<i class="fas fa-hands-helping text-info"></i>',
        'TRAINEE': '<i class="fas fa-user-graduate text-success"></i>',
        'CONSULTANT': '<i class="fas fa-user-check text-secondary"></i>'
    };

    const roleLabels = {
        'LEAD': 'Principal',
        'SUPERVISOR': 'Supervisor',
        'COLLABORATOR': 'Colaborador',
        'TRAINEE': 'En entrenamiento',
        'CONSULTANT': 'Asesoría'
    };

    return collaborators.map(c => `
        <div class="d-flex align-items-center gap-2 mb-2">
            ${roleIcons[c.collaboration_role] || '<i class="fas fa-user"></i>'}
            <strong>${escapeHtml(c.user.name)}</strong>
            <span class="badge bg-light text-dark">${escapeHtml(roleLabels[c.collaboration_role] || c.collaboration_role)}</span>
            ${c.time_invested_minutes ?
                `<small class="text-muted">(${escapeHtml(c.time_invested_minutes)} min)</small>`
                : ''}
        </div>
    `).join('');
}


// ==================== NAV STATE ====================
const NavState = {
    save(key, state) {
        try {
            sessionStorage.setItem('_nav_' + key, JSON.stringify({ ...state, _ts: Date.now() }));
        } catch(e) {}
    },
    load(key, maxAgeMs = 1800000) { // expires after 30 min
        try {
            const raw = sessionStorage.getItem('_nav_' + key);
            if (!raw) return null;
            const s = JSON.parse(raw);
            if (Date.now() - (s._ts || 0) > maxAgeMs) {
                sessionStorage.removeItem('_nav_' + key);
                return null;
            }
            return s;
        } catch(e) { return null; }
    },
    clear(key) {
        try { sessionStorage.removeItem('_nav_' + key); } catch(e) {}
    }
};

// ==================== EXPORT ====================
window.HelpdeskUtils = {
    api,
    showToast,
    escapeHtml,
    errorMessage,
    formatDate,
    formatTimeAgo,
    getStatusBadge,
    getPriorityBadge,
    getAreaBadge,
    renderStarRating,
    showLoading,
    showEmpty,
    confirmDialog,
    goToTicketDetail,
    goToTicketDetailNewTab,
    resolveOrigin,
    initBackButton,
    getAttachments,
    renderCollaborators,
    NavState
};

})();
