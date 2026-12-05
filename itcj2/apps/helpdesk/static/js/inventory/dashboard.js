/**
 * Dashboard de Inventario
 * Carga estadísticas, alertas y gráficas
 */

(function () {
    'use strict';

    // === MODULE STATE ===
    let categoryChart = null;
    let statusChart = null;

    // ==================== STATS RÁPIDAS ====================
    async function loadQuickStats() {
        try {
            const response = await fetch('/api/help-desk/v2/inventory/dashboard/widgets/quick-stats', {
                headers: {
                    'Authorization': `Bearer ${localStorage.getItem('access_token')}`
                }
            });

            if (!response.ok) {
                const errorData = await response.json();
                throw new Error(HelpdeskUtils.errorMessage(errorData, 'Error al cargar estadísticas'));
            }

            const result = await response.json();
            const stats = result.data;

            document.getElementById('stat-total').textContent = stats.total_items || 0;
            document.getElementById('stat-active').textContent = stats.active || 0;
            document.getElementById('stat-maintenance').textContent = stats.in_maintenance || 0;
            document.getElementById('stat-assigned').textContent = stats.assigned_to_users || 0;

        } catch (error) {
            console.error('Error cargando stats:', error);
            const errorMessage = error.message || 'Error desconocido';
            showError(`No se pudieron cargar las estadísticas: ${errorMessage}`);
        }
    }

    // ==================== ALERTAS ====================
    async function loadAlerts() {
        try {
            const response = await fetch('/api/help-desk/v2/inventory/dashboard/widgets/alerts', {
                headers: {
                    'Authorization': `Bearer ${localStorage.getItem('access_token')}`
                }
            });

            if (!response.ok) {
                const errorData = await response.json();
                throw new Error(HelpdeskUtils.errorMessage(errorData, 'Error al cargar alertas'));
            }

            const result = await response.json();
            const alerts = result.data;

            const container = document.getElementById('alerts-container');
            const countBadge = document.getElementById('alerts-count');

            countBadge.textContent = alerts.length;

            if (alerts.length === 0) {
                container.innerHTML = `
                <div class="text-center text-muted py-4">
                    <i class="fas fa-check-circle fa-3x text-success mb-3"></i>
                    <p>No hay alertas pendientes</p>
                </div>
            `;
                return;
            }

            container.innerHTML = alerts.map(alert => `
            <div class="alert alert-${HelpdeskUtils.escapeHtml(alert.type)} alert-dismissible fade show" role="alert">
                <i class="${HelpdeskUtils.escapeHtml(alert.icon)} me-2"></i>
                <strong>${HelpdeskUtils.escapeHtml(alert.title)}</strong><br>
                <small>${HelpdeskUtils.escapeHtml(alert.message)}</small>
                ${alert.action ? `<br><a href="${HelpdeskUtils.escapeHtml(alert.action)}" class="alert-link">Ver detalles →</a>` : ''}
                <button type="button" class="btn-close" data-bs-dismiss="alert" aria-label="Cerrar"></button>
            </div>
        `).join('');

        } catch (error) {
            console.error('Error cargando alertas:', error);
            const errorMessage = error.message || 'Error desconocido';
            showError(`No se pudieron cargar las alertas: ${errorMessage}`);
        }
    }

    // ==================== GRÁFICA POR CATEGORÍA ====================
    async function loadCategoryChart() {
        try {
            const response = await fetch('/api/help-desk/v2/inventory/dashboard/widgets/category-chart', {
                headers: {
                    'Authorization': `Bearer ${localStorage.getItem('access_token')}`
                }
            });

            if (!response.ok) {
                const errorData = await response.json();
                throw new Error(HelpdeskUtils.errorMessage(errorData, 'Error al cargar gráfica'));
            }

            const result = await response.json();
            const chartData = result.data;

            const ctx = document.getElementById('categoryChart').getContext('2d');

            // Destroy existing instance before recreating (avoid "canvas already in use")
            if (categoryChart) {
                categoryChart.destroy();
                categoryChart = null;
            }

            categoryChart = new Chart(ctx, {
                type: 'pie',
                data: chartData,
                options: {
                    responsive: true,
                    maintainAspectRatio: false,
                    plugins: {
                        legend: {
                            position: 'bottom',
                            labels: {
                                boxWidth: 12,
                                padding: 10,
                                font: { size: 11 }
                            }
                        },
                        tooltip: {
                            callbacks: {
                                label: function (context) {
                                    const label = context.label || '';
                                    const value = context.parsed || 0;
                                    const total = context.dataset.data.reduce((a, b) => a + b, 0);
                                    const percentage = ((value / total) * 100).toFixed(1);
                                    return `${label}: ${value} (${percentage}%)`;
                                }
                            }
                        }
                    }
                }
            });

        } catch (error) {
            console.error('Error cargando gráfica de categorías:', error);
            const errorMessage = error.message || 'Error desconocido';
            showError(`No se pudo cargar la gráfica de categorías: ${errorMessage}`);
        }
    }

    // ==================== GRÁFICA POR ESTADO ====================
    async function loadStatusChart() {
        try {
            const response = await fetch('/api/help-desk/v2/inventory/dashboard/widgets/status-chart', {
                headers: {
                    'Authorization': `Bearer ${localStorage.getItem('access_token')}`
                }
            });

            if (!response.ok) {
                const errorData = await response.json();
                throw new Error(HelpdeskUtils.errorMessage(errorData, 'Error al cargar gráfica'));
            }

            const result = await response.json();
            const chartData = result.data;

            const ctx = document.getElementById('statusChart').getContext('2d');

            // Destroy existing instance before recreating (avoid "canvas already in use")
            if (statusChart) {
                statusChart.destroy();
                statusChart = null;
            }

            statusChart = new Chart(ctx, {
                type: 'doughnut',
                data: chartData,
                options: {
                    responsive: true,
                    maintainAspectRatio: false,
                    plugins: {
                        legend: {
                            position: 'bottom',
                            labels: {
                                boxWidth: 12,
                                padding: 10,
                                font: { size: 11 }
                            }
                        },
                        tooltip: {
                            callbacks: {
                                label: function (context) {
                                    const label = context.label || '';
                                    const value = context.parsed || 0;
                                    const total = context.dataset.data.reduce((a, b) => a + b, 0);
                                    const percentage = ((value / total) * 100).toFixed(1);
                                    return `${label}: ${value} (${percentage}%)`;
                                }
                            }
                        }
                    }
                }
            });

        } catch (error) {
            console.error('Error cargando gráfica de estados:', error);
            const errorMessage = error.message || 'Error desconocido';
            showError(`No se pudo cargar la gráfica de estados: ${errorMessage}`);
        }
    }

    // ==================== ACTIVIDAD RECIENTE ====================
    async function loadRecentActivity() {
        try {
            const response = await fetch('/api/help-desk/v2/inventory/dashboard/widgets/recent-activity?limit=10', {
                headers: {
                    'Authorization': `Bearer ${localStorage.getItem('access_token')}`
                }
            });

            if (!response.ok) {
                const errorData = await response.json();
                throw new Error(HelpdeskUtils.errorMessage(errorData, 'Error al cargar actividad'));
            }

            const result = await response.json();
            const activities = result.data;

            const tbody = document.querySelector('#recent-activity-table tbody');

            if (activities.length === 0) {
                tbody.innerHTML = `
                <tr>
                    <td colspan="5" class="text-center text-muted py-4">
                        No hay actividad reciente
                    </td>
                </tr>
            `;
                return;
            }

            tbody.innerHTML = activities.map(activity => {
                const date = new Date(activity.timestamp);
                const dateStr = date.toLocaleDateString('es-MX', {
                    day: '2-digit',
                    month: 'short',
                    hour: '2-digit',
                    minute: '2-digit'
                });

                const eventBadge = getEventBadge(activity.event_type);

                return `
                <tr>
                    <td class="text-nowrap">
                        <small class="text-muted">${dateStr}</small>
                    </td>
                    <td>
                        <span class="badge bg-${eventBadge.color}">
                            ${HelpdeskUtils.escapeHtml(activity.event_description)}
                        </span>
                    </td>
                    <td>
                        <a href="/help-desk/inventory/items/${Number(activity.item.id)}">
                            ${HelpdeskUtils.escapeHtml(activity.item.display_name)}
                        </a>
                    </td>
                    <td>
                        <small>${HelpdeskUtils.escapeHtml(activity.performed_by.full_name)}</small>
                    </td>
                    <td>
                        <small class="text-muted">${HelpdeskUtils.escapeHtml(activity.notes || '-')}</small>
                    </td>
                </tr>
            `;
            }).join('');

        } catch (error) {
            console.error('Error cargando actividad:', error);
            const errorMessage = error.message || 'Error desconocido';
            showError(`No se pudo cargar la actividad reciente: ${errorMessage}`);
        }
    }

    // ==================== HELPERS ====================
    function getEventBadge(eventType) {
        const badges = {
            'REGISTERED': { color: 'success' },
            'ASSIGNED_TO_USER': { color: 'info' },
            'REASSIGNED': { color: 'warning' },
            'UNASSIGNED': { color: 'secondary' },
            'STATUS_CHANGED': { color: 'primary' },
            'MAINTENANCE_COMPLETED': { color: 'success' },
            'DEACTIVATED': { color: 'danger' },
            'TRANSFERRED': { color: 'info' }
        };
        return badges[eventType] || { color: 'secondary' };
    }

    function showError(message) {
        HelpdeskUtils.showToast(message, 'error');
    }

    // ==================== HTMX PAGE LIFECYCLE ====================
    window.HelpdeskPage.page('inventory_dashboard', {
        init() {
            // No server data needed via data-*
            loadQuickStats();
            loadAlerts();
            loadCategoryChart();
            loadStatusChart();
            loadRecentActivity();
        },

        destroy() {
            if (categoryChart) {
                categoryChart.destroy();
                categoryChart = null;
            }
            if (statusChart) {
                statusChart.destroy();
                statusChart = null;
            }
        }
    });
})();
