'use strict';
(function () {

    const API_BASE = '/api/help-desk/v2/inventory';

    let el = {};

    // Selected items: Map<item_id, { item, notes }>
    const selectedItems = new Map();
    let searchTimer = null;

    // Handlers stored by reference for cleanup
    let _itemSearchHandler = null;
    let _itemSearchKeydownHandler = null;
    let _docClickHandler = null;
    let _btnDraftHandler = null;
    let _btnSubmitHandler = null;

    // ── Reason counter ────────────────────────────────────────────────────────
    function onReasonInput() {
        const len = el.reasonInput.value.length;
        el.reasonChars.textContent = len;
        updateButtons();
    }

    // ── Item search ───────────────────────────────────────────────────────────
    function onItemSearchInput() {
        clearTimeout(searchTimer);
        const q = el.itemSearch.value.trim();
        if (!q) { hideResults(); return; }
        searchTimer = setTimeout(() => searchItems(q), 300);
    }

    function onItemSearchKeydown(e) {
        if (e.key === 'Escape') hideResults();
    }

    function onDocClick(e) {
        if (!el.itemSearch.contains(e.target) && !el.searchResults.contains(e.target)) {
            hideResults();
        }
    }

    async function searchItems(q) {
        try {
            const res = await fetch(`${API_BASE}/items?search=${encodeURIComponent(q)}&per_page=10`, {
                headers: { 'Authorization': `Bearer ${localStorage.getItem('access_token')}` }
            });
            if (!res.ok) return;
            const json = await res.json();
            const items = json.data || [];
            renderResults(items);
        } catch (_) {
            hideResults();
        }
    }

    function renderResults(items) {
        if (!items.length) {
            el.searchResults.innerHTML = `<div class="search-result-item text-muted small">Sin resultados</div>`;
            el.searchResults.style.display = 'block';
            return;
        }
        el.searchResults.innerHTML = items.map(item => {
            if (selectedItems.has(item.id)) return '';
            const serial = item.itcj_serial || item.supplier_serial || '—';
            return `<div class="search-result-item" data-id="${Number(item.id)}" data-json="${HelpdeskUtils.escapeHtml(JSON.stringify({
                id: item.id,
                inventory_number: item.inventory_number,
                brand: item.brand,
                model: item.model,
                supplier_serial: item.supplier_serial,
                itcj_serial: item.itcj_serial,
                department: item.department ? item.department.name : null,
            }))}">
                <span class="fw-bold">${HelpdeskUtils.escapeHtml(item.inventory_number)}</span>
                <span class="text-muted small ms-1">${HelpdeskUtils.escapeHtml(item.brand || '')} ${HelpdeskUtils.escapeHtml(item.model || '')}</span>
                <span class="float-end text-muted small">${HelpdeskUtils.escapeHtml(serial)}</span>
            </div>`;
        }).join('') || `<div class="search-result-item text-muted small">Todos los resultados ya están seleccionados</div>`;
        el.searchResults.style.display = 'block';

        el.searchResults.querySelectorAll('.search-result-item[data-id]').forEach(row => {
            row.addEventListener('click', () => {
                const item = JSON.parse(row.dataset.json);
                addItem(item);
                el.itemSearch.value = '';
                hideResults();
            });
        });
    }

    function hideResults() {
        el.searchResults.style.display = 'none';
        el.searchResults.innerHTML = '';
    }

    // ── Selected items list ───────────────────────────────────────────────────
    function addItem(item) {
        if (selectedItems.has(item.id)) return;
        selectedItems.set(item.id, { item, notes: '' });
        renderSelectedList();
        updateButtons();
    }

    function removeItem(id) {
        selectedItems.delete(id);
        renderSelectedList();
        updateButtons();
    }

    function renderSelectedList() {
        if (!selectedItems.size) {
            el.selectedList.innerHTML = '';
            el.itemsCount.textContent = '0';
            el.summaryCount.textContent = '0';
            return;
        }
        el.itemsCount.textContent = selectedItems.size;
        el.summaryCount.textContent = selectedItems.size;

        el.selectedList.innerHTML = Array.from(selectedItems.values()).map(({ item, notes }) => {
            const serial = item.itcj_serial || item.supplier_serial || '—';
            const dept   = item.department || '—';
            return `<div class="item-row" data-id="${Number(item.id)}">
                <div class="d-flex justify-content-between align-items-start">
                    <div>
                        <span class="fw-bold">${HelpdeskUtils.escapeHtml(item.inventory_number)}</span>
                        <span class="text-muted small ms-2">${HelpdeskUtils.escapeHtml(item.brand || '')} ${HelpdeskUtils.escapeHtml(item.model || '')}</span>
                        <br>
                        <small class="text-muted">Serial: ${HelpdeskUtils.escapeHtml(serial)} &bull; Depto: ${HelpdeskUtils.escapeHtml(dept)}</small>
                    </div>
                    <span class="remove-btn ms-2" data-remove="${Number(item.id)}" title="Quitar">
                        <i class="fas fa-times-circle"></i>
                    </span>
                </div>
                <div class="mt-2">
                    <input type="text" class="form-control form-control-sm item-notes"
                           data-item-id="${Number(item.id)}"
                           placeholder="Notas opcionales para este equipo..."
                           value="${HelpdeskUtils.escapeHtml(notes)}">
                </div>
            </div>`;
        }).join('');

        el.selectedList.querySelectorAll('[data-remove]').forEach(btn => {
            btn.addEventListener('click', () => removeItem(parseInt(btn.dataset.remove)));
        });
        el.selectedList.querySelectorAll('.item-notes').forEach(input => {
            input.addEventListener('input', () => {
                const id = parseInt(input.dataset.itemId);
                const entry = selectedItems.get(id);
                if (entry) entry.notes = input.value;
            });
        });
    }

    // ── Approval mode ─────────────────────────────────────────────────────────
    function onApprovalModeChange() {
        const isDocumento = el.optDocumento.checked;
        el.docUploadWrapper.style.display = isDocumento ? 'block' : 'none';
        el.approvalModeError.classList.add('d-none');
        updateButtons();
        updateSummaryFlow();
    }

    function updateSummaryFlow() {
        const summaryFlow = document.getElementById('summary-flow');
        if (!summaryFlow) return;
        if (el.optOficio.checked) {
            summaryFlow.textContent = 'Oficio → Jefe RM → Subdirector → Director';
        } else if (el.optDocumento.checked) {
            summaryFlow.textContent = 'Documento → Aprobación Centro de Cómputo';
        } else {
            summaryFlow.textContent = 'Selecciona un modo (Paso 3)';
        }
    }

    // ── Buttons state ─────────────────────────────────────────────────────────
    function updateButtons() {
        const hasReason = el.reasonInput.value.trim().length >= 5;
        const hasItems  = selectedItems.size > 0;
        const hasMode   = el.optOficio.checked || el.optDocumento.checked;
        el.btnDraft.disabled  = !(hasReason && hasItems);
        el.btnSubmit.disabled = !(hasReason && hasItems && hasMode);
    }

    // ── Save ──────────────────────────────────────────────────────────────────
    async function save(andSubmit) {
        const reason = el.reasonInput.value.trim();
        if (!reason || selectedItems.size === 0) return;

        // Validate approval mode when submitting
        if (andSubmit) {
            const hasMode = el.optOficio.checked || el.optDocumento.checked;
            if (!hasMode) {
                el.approvalModeError.classList.remove('d-none');
                el.approvalModeError.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
                return;
            }
        }

        el.btnDraft.disabled  = true;
        el.btnSubmit.disabled = true;

        try {
            // Build notes map: { item_id: notes }
            const notesMap = {};
            Array.from(selectedItems.values()).forEach(({ item, notes }) => {
                if (notes) notesMap[item.id] = notes;
            });

            // Single POST: create request with items included
            const createRes = await fetch(`${API_BASE}/retirement-requests`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json', 'Authorization': `Bearer ${localStorage.getItem('access_token')}` },
                body: JSON.stringify({
                    reason,
                    item_ids: Array.from(selectedItems.keys()),
                    notes_map: notesMap,
                }),
            });
            if (!createRes.ok) {
                const err = await createRes.json();
                throw new Error(HelpdeskUtils.errorMessage(err, 'Error al crear la solicitud'));
            }
            const created = await createRes.json();
            const reqId = created.data.id;

            if (andSubmit) {
                if (el.optOficio.checked) {
                    // Modo oficio: generar PDF (marca oficio_data en backend) + descarga automática
                    const genRes = await fetch(`${API_BASE}/retirement-requests/${reqId}/generate-document?format=pdf`, {
                        headers: { 'Authorization': `Bearer ${localStorage.getItem('access_token')}` }
                    });
                    if (!genRes.ok) {
                        const err = await genRes.json().catch(() => ({}));
                        throw new Error(HelpdeskUtils.errorMessage(err, 'Error al generar el oficio'));
                    }
                    const blob = await genRes.blob();
                    const url = URL.createObjectURL(blob);
                    const a = document.createElement('a');
                    a.href = url;
                    a.download = `${reqId}-oficio.pdf`;
                    a.click();
                    URL.revokeObjectURL(url);

                } else if (el.optDocumento.checked) {
                    // Modo documento físico: adjuntar archivo si se proporcionó
                    const docFile = el.docInput ? el.docInput.files[0] : null;
                    if (docFile) {
                        const fd = new FormData();
                        fd.append('file', docFile);
                        await fetch(`${API_BASE}/retirement-requests/${reqId}/attach`, {
                            method: 'POST',
                            headers: { 'Authorization': `Bearer ${localStorage.getItem('access_token')}` },
                            body: fd,
                        });
                    }
                }

                // Enviar a revisión (ambos modos)
                const submitRes = await fetch(`${API_BASE}/retirement-requests/${reqId}/submit`, {
                    method: 'POST',
                    headers: { 'Authorization': `Bearer ${localStorage.getItem('access_token')}` },
                });
                if (!submitRes.ok) {
                    const err = await submitRes.json();
                    throw new Error(HelpdeskUtils.errorMessage(err, 'Error al enviar la solicitud'));
                }

            } else {
                // Modo borrador: adjuntar documento si ya fue seleccionado (opcional)
                const docFile = el.docInput ? el.docInput.files[0] : null;
                if (docFile && el.optDocumento.checked) {
                    const fd = new FormData();
                    fd.append('file', docFile);
                    await fetch(`${API_BASE}/retirement-requests/${reqId}/attach`, {
                        method: 'POST',
                        headers: { 'Authorization': `Bearer ${localStorage.getItem('access_token')}` },
                        body: fd,
                    });
                }
            }

            window.HelpdeskPage.navigate(`/help-desk/inventory/retirement-requests/${reqId}`);

        } catch (err) {
            window.HelpdeskUtils.showToast('Error: ' + err.message, 'danger');
            el.btnDraft.disabled  = false;
            el.btnSubmit.disabled = false;
            updateButtons();
        }
    }

    // ── Pre-load items from URL query params ──────────────────────────────────
    async function preloadItemsFromUrl() {
        const params = new URLSearchParams(window.location.search);

        // Single item: ?item_id=X
        const singleId = params.get('item_id');
        // Multiple items: ?item_ids=1,2,3
        const multiIds = params.get('item_ids');

        const ids = [];
        if (singleId) ids.push(singleId);
        if (multiIds) multiIds.split(',').forEach(id => { if (id.trim()) ids.push(id.trim()); });

        if (!ids.length) return;

        await Promise.all(ids.map(async (itemId) => {
            try {
                const res = await fetch(`${API_BASE}/items/${itemId}`, {
                    headers: { 'Authorization': `Bearer ${localStorage.getItem('access_token')}` }
                });
                if (!res.ok) return;
                const json = await res.json();
                const item = json.data;
                if (!item) return;
                addItem({
                    id: item.id,
                    inventory_number: item.inventory_number,
                    brand: item.brand,
                    model: item.model,
                    supplier_serial: item.supplier_serial,
                    itcj_serial: item.itcj_serial,
                    department: item.department ? item.department.name : null,
                });
            } catch (_) { /* ignore */ }
        }));
    }

    // ── Init ──────────────────────────────────────────────────────────────────
    function init() {
        el = {
            reasonInput:       document.getElementById('reason-input'),
            reasonChars:       document.getElementById('reason-chars'),
            itemSearch:        document.getElementById('item-search-input'),
            searchResults:     document.getElementById('items-search-results'),
            selectedList:      document.getElementById('selected-items-list'),
            itemsCount:        document.getElementById('items-count'),
            summaryCount:      document.getElementById('summary-items-count'),
            docInput:          document.getElementById('document-input'),
            btnDraft:          document.getElementById('btn-save-draft'),
            btnSubmit:         document.getElementById('btn-save-submit'),
            optOficio:         document.getElementById('opt-oficio'),
            optDocumento:      document.getElementById('opt-documento'),
            docUploadWrapper:  document.getElementById('doc-upload-wrapper'),
            approvalModeError: document.getElementById('approval-mode-error'),
        };

        _itemSearchHandler = onItemSearchInput;
        _itemSearchKeydownHandler = onItemSearchKeydown;
        _docClickHandler = onDocClick;
        _btnDraftHandler = () => save(false);
        _btnSubmitHandler = () => save(true);

        el.reasonInput.addEventListener('input', onReasonInput);
        el.itemSearch.addEventListener('input', _itemSearchHandler);
        el.itemSearch.addEventListener('keydown', _itemSearchKeydownHandler);
        document.addEventListener('click', _docClickHandler);

        document.querySelectorAll('input[name="approvalMode"]').forEach(radio => {
            radio.addEventListener('change', onApprovalModeChange);
        });

        el.btnDraft.addEventListener('click', _btnDraftHandler);
        el.btnSubmit.addEventListener('click', _btnSubmitHandler);

        updateButtons();
        preloadItemsFromUrl();
    }

    // ── Destroy ───────────────────────────────────────────────────────────────
    function destroy() {
        clearTimeout(searchTimer);
        searchTimer = null;

        if (el.itemSearch && _itemSearchHandler) {
            el.itemSearch.removeEventListener('input', _itemSearchHandler);
        }
        if (el.itemSearch && _itemSearchKeydownHandler) {
            el.itemSearch.removeEventListener('keydown', _itemSearchKeydownHandler);
        }
        if (_docClickHandler) {
            document.removeEventListener('click', _docClickHandler);
        }
        if (el.btnDraft && _btnDraftHandler) {
            el.btnDraft.removeEventListener('click', _btnDraftHandler);
        }
        if (el.btnSubmit && _btnSubmitHandler) {
            el.btnSubmit.removeEventListener('click', _btnSubmitHandler);
        }

        _itemSearchHandler = null;
        _itemSearchKeydownHandler = null;
        _docClickHandler = null;
        _btnDraftHandler = null;
        _btnSubmitHandler = null;
        el = {};
    }

    window.HelpdeskPage.page('inventory_retirement_retirement_request_create', { init, destroy });

})();
