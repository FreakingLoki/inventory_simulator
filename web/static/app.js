/* WMS Simulator v2.1 — Self-Contained Vanilla JS SPA */
(() => {
  'use strict';

  const PERIODS = [
    ['all', 'All Time'],
    ['daily', 'Daily'],
    ['weekly', 'Weekly'],
    ['monthly', 'Monthly'],
    ['quarterly', 'Quarterly'],
    ['fiscal_year', 'FY'],
    ['yoy', 'YoY'],
  ];

  const THEME_OPTIONS = [
    { id: 'light', label: 'Light', desc: 'Clean daytime workspace', swatches: ['#f4f6f9', '#2563eb', '#059669', '#dc2626'] },
    { id: 'dark', label: 'Dark', desc: 'Low-glare night mode', swatches: ['#0b1120', '#3b82f6', '#34d399', '#f87171'] },
    { id: 'high-contrast', label: 'High Contrast', desc: 'WCAG AAA bold outlines', swatches: ['#000000', '#38bdf8', '#4ade80', '#ff6b6b'] },
  ];

  const COLOR_VISION_OPTIONS = [
    { id: 'default', label: 'Standard', desc: 'Default palette', swatches: ['#2563eb', '#059669', '#d97706', '#dc2626'] },
    { id: 'deuteranopia', label: 'Deuteranopia', desc: 'Red-green safe (Okabe-Ito)', swatches: ['#0072b2', '#0284c7', '#e69f00', '#c2410c'] },
    { id: 'protanopia', label: 'Protanopia', desc: 'Red-weak safe (Blue/Magenta)', swatches: ['#0066cc', '#008080', '#d97706', '#a21caf'] },
    { id: 'tritanopia', label: 'Tritanopia', desc: 'Blue-yellow safe (Teal/Crimson)', swatches: ['#0f766e', '#0d9488', '#7e22ce', '#be123c'] },
    { id: 'achromatopsia', label: 'Achromatopsia', desc: 'Monochrome + border patterns', swatches: ['#111827', '#4b5563', '#9ca3af', '#e5e7eb'] },
  ];

  const state = {
    token: localStorage.getItem('wms_token') || null,
    user: null,
    permissions: [],
    activeView: null,
    cart: [],
    catalogTab: 'products',
    catalogPage: 1,
    purchasingTab: 'low-stock',
    warehouseFilter: 'all',
    warehouseHorizon: 'month',
    auditTab: 'books',
    dashboardPeriod: 'all',
    ordersPeriod: 'all',
    auditPeriod: 'all',
    customersPeriod: 'all',
    selectedCrmAccount: null,
    theme: localStorage.getItem('wms_theme') || 'light',
    colorVision: localStorage.getItem('wms_color_vision') || 'default',
  };

  const NAV_DEFS = [
    { id: 'dashboard', label: 'Dashboard', subtitle: 'Executive KPI overview & financial trends', perms: ['FINANCE_KPI'] },
    { id: 'quotes', label: 'Quote & Cart', subtitle: 'Type-to-search quoting, UOM rules, estimators & checkout', perms: ['QUOTE_ORDER'] },
    { id: 'orders', label: 'Order History', subtitle: 'Sales ledger, invoice lookup & department KPIs', perms: ['ORDER_HISTORY'] },
    { id: 'fulfillment', label: 'Fulfillment', subtitle: 'Open allocations, pick tickets & shipping', perms: ['FULFILLMENT'] },
    { id: 'catalog', label: 'Catalog & Kits', subtitle: 'Products, manager-gated pricing, counts & BOM rules', perms: ['CATALOG_VIEW'] },
    { id: 'purchasing', label: 'Purchasing', subtitle: 'Multi-supplier sourcing, inventory POs & non-inventory expense POs', perms: ['PURCHASING', 'PURCHASING_VIEW', 'EXPENSE_PO_MANAGE', 'EXPENSE_PO_APPROVE'] },
    { id: 'warehouse', label: 'Warehouse Bins', subtitle: 'Capacity projection, bin search & putaway slotting', perms: ['WAREHOUSE_MANAGE', 'CATALOG_VIEW'] },
    { id: 'auditing', label: 'Auditing', subtitle: 'Cycle count books, stock ledger & database change audit trail', perms: ['AUDITING', 'CHANGE_LOG_VIEW'] },
    { id: 'customers', label: 'Customers & AR', subtitle: 'Searchable accounts, credit limits & payment ledger', perms: ['CUSTOMER_VIEW'] },
    { id: 'crm', label: 'Customer Service', subtitle: '360° CRM profiles, delivery/billing addresses & tokenized payment vault', perms: ['CRM_VIEW', 'CUSTOMER_VIEW'] },
    { id: 'users', label: 'Users & Roles', subtitle: 'Account security, team password resets & RBAC', perms: ['*ANY*'] },
  ];

  // --- Helpers ---
  const $ = (sel, root = document) => root.querySelector(sel);
  const esc = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const money = (v) => `$${Number(v || 0).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
  const signedMoney = (v) => {
    const n = Number(v || 0);
    if (n > 0) return `<span class="val-pos">+${money(n)}</span>`;
    if (n < 0) return `<span class="val-neg">-${money(Math.abs(n))}</span>`;
    return '$0.00';
  };
  const num = (v) => Number(v || 0).toLocaleString('en-US');
  const tip = (label, text) => `<span class="has-tip" tabindex="0" data-tip="${esc(text)}">${esc(label)}<span class="tip-icon" aria-hidden="true">?</span></span>`;

  function initTooltips() {
    const el = $('#wms-tooltip');
    if (!el) return;
    let activeTarget = null;
    const position = (target) => {
      const rect = target.getBoundingClientRect();
      el.classList.remove('hidden');
      const tw = el.offsetWidth;
      const th = el.offsetHeight;
      let top = rect.bottom + 8;
      if (top + th > window.innerHeight - 10) top = Math.max(8, rect.top - th - 8);
      let left = rect.left + rect.width / 2 - tw / 2;
      left = Math.max(8, Math.min(left, window.innerWidth - tw - 8));
      el.style.top = `${top}px`;
      el.style.left = `${left}px`;
    };
    const show = (target) => {
      const text = target?.getAttribute('data-tip');
      if (!text) return;
      activeTarget = target;
      el.textContent = text;
      position(target);
    };
    const hide = (target) => {
      if (!target || target === activeTarget) {
        activeTarget = null;
        el.classList.add('hidden');
      }
    };
    document.addEventListener('mouseover', (e) => {
      const t = e.target.closest?.('[data-tip]');
      if (t) show(t);
    });
    document.addEventListener('mouseout', (e) => {
      const t = e.target.closest?.('[data-tip]');
      if (t && !t.contains(e.relatedTarget)) hide(t);
    });
    document.addEventListener('focusin', (e) => {
      const t = e.target.closest?.('[data-tip]');
      if (t) show(t);
    });
    document.addEventListener('focusout', (e) => {
      const t = e.target.closest?.('[data-tip]');
      if (t) hide(t);
    });
    window.addEventListener('scroll', () => { if (activeTarget) hide(); }, true);
  }
  initTooltips();

  function hasPerm(perm) {
    if (!state.user) return false;
    if (perm === '*ANY*') return true;
    return state.user.role === 'ADMIN' || state.permissions.includes('*') || state.permissions.includes(perm);
  }
  function hasAnyPerm(perms) { return perms.some(hasPerm); }

  function navLabel(def) {
    if (def.id !== 'users') return def.label;
    if (hasPerm('USER_MANAGE')) return 'Users & Roles';
    if (hasPerm('TEAM_PASSWORD_RESET')) return 'Team & Account';
    return 'My Account';
  }

  function toast(msg, type = 'success') {
    const el = document.createElement('div');
    el.className = `toast toast-${type}`;
    el.textContent = msg;
    $('#toast-container').appendChild(el);
    setTimeout(() => el.remove(), 4000);
  }

  function openModal(title, html) {
    $('#modal-title').textContent = title;
    $('#modal-body').innerHTML = html;
    $('#modal-overlay').classList.remove('hidden');
  }
  function closeModal() { $('#modal-overlay').classList.add('hidden'); }
  $('#modal-close').onclick = closeModal;
  $('#modal-overlay').addEventListener('click', (e) => { if (e.target.id === 'modal-overlay') closeModal(); });

  // --- Display Themes & Color Vision Accessibility ---
  function applyDisplaySettings(theme, colorVision, { persistLocal = true } = {}) {
    const validT = THEME_OPTIONS.some((o) => o.id === theme) ? theme : 'light';
    const validCV = COLOR_VISION_OPTIONS.some((o) => o.id === colorVision) ? colorVision : 'default';
    state.theme = validT;
    state.colorVision = validCV;
    document.documentElement.dataset.theme = validT;
    document.documentElement.dataset.colorVision = validCV;
    if (persistLocal) {
      try {
        localStorage.setItem('wms_theme', validT);
        localStorage.setItem('wms_color_vision', validCV);
      } catch {}
    }
  }

  async function saveDisplaySettings(theme, colorVision) {
    applyDisplaySettings(theme, colorVision);
    if (state.activeView === 'dashboard') {
      renderDashboard().catch(() => {});
    }
    if (!state.token) {
      toast('Display preview updated (sign in to save to your profile).', 'info');
      return;
    }
    try {
      const res = await api('/api/auth/preferences', {
        method: 'PATCH',
        body: JSON.stringify({
          theme_preference: state.theme,
          color_vision_mode: state.colorVision,
        }),
      });
      if (res.user) state.user = res.user;
      toast('Display preferences saved.');
    } catch (err) {
      toast(err.message, 'error');
    }
  }

  function buildDisplaySettingsMarkup() {
    return `
      <div class="display-settings-panel">
        <div class="display-section-title">Appearance Theme</div>
        <div class="display-grid mb-2">
          ${THEME_OPTIONS.map((t) => `
            <button type="button" class="theme-option ${state.theme === t.id ? 'active' : ''}" data-theme-choice="${t.id}">
              <span class="swatch-row">${t.swatches.map((c) => `<span class="swatch" style="background:${c};"></span>`).join('')}</span>
              <span class="theme-option-title">${esc(t.label)}</span>
              <span class="theme-option-sub">${esc(t.desc)}</span>
            </button>`).join('')}
        </div>

        <div class="display-section-title">Color Vision Mode</div>
        <div class="display-grid">
          ${COLOR_VISION_OPTIONS.map((m) => `
            <button type="button" class="theme-option ${state.colorVision === m.id ? 'active' : ''}" data-cv-choice="${m.id}">
              <span class="swatch-row">${m.swatches.map((c) => `<span class="swatch" style="background:${c};"></span>`).join('')}</span>
              <span class="theme-option-title">${esc(m.label)}</span>
              <span class="theme-option-sub">${esc(m.desc)}</span>
            </button>`).join('')}
        </div>

        <div class="preview-strip">
          <div class="flex-between">
            <span class="display-section-title" style="margin:0;">Live Semantic Preview</span>
            <button type="button" class="btn btn-outline btn-sm" data-display-reset="1">Reset to Default</button>
          </div>
          <div class="flex wrap">
            ${statusBadge('SHIPPED')}
            ${statusBadge('PARTIAL')}
            ${statusBadge('BACKORDERED')}
            ${statusBadge('OPEN')}
            <span class="sm">Variance: ${signedMoney(1250)} / ${signedMoney(-420)}</span>
          </div>
          <div class="preview-bars">
            <div>
              <div class="sm muted">Normal (45%)</div>
              <div class="progress-track"><div class="progress-fill" style="width:45%;background:var(--emerald);"></div></div>
            </div>
            <div>
              <div class="sm muted">Warning (85%)</div>
              <div class="progress-track"><div class="progress-fill" style="width:85%;background:var(--amber);"></div></div>
            </div>
            <div>
              <div class="sm muted">Overflow (100%+)</div>
              <div class="progress-track"><div class="progress-fill" style="width:100%;background:var(--rose);"></div></div>
            </div>
          </div>
        </div>
      </div>`;
  }

  function bindDisplaySettingsHandlers(rootEl) {
    if (!rootEl) return;
    const syncActive = () => {
      rootEl.querySelectorAll('[data-theme-choice]').forEach((b) => {
        b.classList.toggle('active', b.dataset.themeChoice === state.theme);
      });
      rootEl.querySelectorAll('[data-cv-choice]').forEach((b) => {
        b.classList.toggle('active', b.dataset.cvChoice === state.colorVision);
      });
    };
    rootEl.querySelectorAll('[data-theme-choice]').forEach((btn) => {
      btn.onclick = () => {
        saveDisplaySettings(btn.dataset.themeChoice, state.colorVision);
        syncActive();
      };
    });
    rootEl.querySelectorAll('[data-cv-choice]').forEach((btn) => {
      btn.onclick = () => {
        saveDisplaySettings(state.theme, btn.dataset.cvChoice);
        syncActive();
      };
    });
    const resetBtn = rootEl.querySelector('[data-display-reset]');
    if (resetBtn) {
      resetBtn.onclick = () => {
        saveDisplaySettings('light', 'default');
        syncActive();
      };
    }
  }

  function openDisplaySettingsModal() {
    openModal('Display & Accessibility Settings', buildDisplaySettingsMarkup());
    bindDisplaySettingsHandlers($('#modal-body'));
  }
  if ($('#login-display-btn')) $('#login-display-btn').onclick = openDisplaySettingsModal;
  if ($('#display-settings-btn')) $('#display-settings-btn').onclick = openDisplaySettingsModal;

  applyDisplaySettings(state.theme, state.colorVision, { persistLocal: false });

  async function api(path, opts = {}) {
    const headers = Object.assign({ 'Content-Type': 'application/json' }, opts.headers || {});
    if (state.token) headers.Authorization = `Bearer ${state.token}`;
    const res = await fetch(path, Object.assign({}, opts, { headers }));
    if (res.status === 401 && path !== '/api/auth/login') {
      logout();
      throw new Error('Session expired. Please sign in again.');
    }
    const contentType = res.headers.get('content-type') || '';
    const data = contentType.includes('application/json') ? await res.json() : await res.text();
    if (!res.ok) {
      const detail = typeof data === 'object' ? (data.detail?.message || data.detail || 'Request failed') : data;
      const err = new Error(typeof detail === 'string' ? detail : JSON.stringify(detail));
      err.status = res.status;
      err.payload = data;
      throw err;
    }
    return data;
  }

  async function downloadCsv(reportType, filename) {
    try {
      const res = await fetch(`/api/analytics/export/${reportType}`, {
        headers: { Authorization: `Bearer ${state.token}` },
      });
      if (!res.ok) throw new Error('No data available to export.');
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url; a.download = filename; a.click();
      URL.revokeObjectURL(url);
      toast(`Exported ${filename}`);
    } catch (e) { toast(e.message, 'error'); }
  }

  function statusBadge(s) {
    const up = String(s || '').toUpperCase();
    const map = {
      SHIPPED: 'badge-emerald', RECEIVED: 'badge-emerald', COMPLETED: 'badge-emerald', READY: 'badge-emerald',
      ACTIVE: 'badge-emerald', CURRENT: 'badge-emerald', OK: 'badge-emerald',
      ALLOCATED: 'badge-indigo', OPEN: 'badge-indigo', PARTIAL: 'badge-amber', 'LOW STOCK': 'badge-amber',
      CANCELLED: 'badge-slate', INACTIVE: 'badge-slate',
      BACKORDERED: 'badge-rose', 'OUT OF STOCK': 'badge-rose', HIGH: 'badge-rose', '90+d': 'badge-rose',
      '61-90d': 'badge-amber', '31-60d': 'badge-amber', '0-30d': 'badge-indigo', 'NO PAYMENT': 'badge-amber',
      REQUIRED: 'badge-indigo', OPTIONAL: 'badge-emerald', IGNORE: 'badge-slate',
      PENDING_APPROVAL: 'badge-amber', APPROVED: 'badge-indigo', REJECTED: 'badge-rose',
      OPEN_AP: 'badge-amber', PAID: 'badge-emerald', UNBILLED: 'badge-slate', PREFERRED: 'badge-emerald',
      DELIVERY: 'badge-indigo', BILLING: 'badge-slate', CREDIT_CARD: 'badge-indigo', ACH: 'badge-emerald',
    };
    return `<span class="badge ${map[up] || 'badge-slate'}">${esc(s)}</span>`;
  }

  function yoyChip(deltaPct, unit = '%') {
    if (deltaPct === null || deltaPct === undefined) return '';
    const cls = deltaPct >= 0 ? 'yoy-up' : 'yoy-down';
    const sign = deltaPct > 0 ? '+' : '';
    return `<span class="yoy-chip ${cls}">${sign}${deltaPct}${unit} YoY</span>`;
  }

  function renderPeriodBar(activePeriod, dataAttr, dateRange) {
    const rangeText = (dateRange && dateRange.start_date)
      ? `<span class="sm muted" style="margin-left:auto;">${esc(dateRange.start_date)} to ${esc(dateRange.end_date)}</span>`
      : '<span class="sm muted" style="margin-left:auto;">All recorded history</span>';
    return `<div class="period-bar">
      ${PERIODS.map(([k, lbl]) => `<button type="button" class="period-btn ${activePeriod === k ? 'active' : ''}" ${dataAttr}="${k}">${lbl}</button>`).join('')}
      ${rangeText}
    </div>`;
  }

  /**
   * Reusable Type-to-Search Combobox.
   * Users type an ID or description; dropdown narrows live until 1 or 0 remain.
   */
  function createSearchSelect({ container, items, placeholder, initialValue = '', onSelect }) {
    let selected = items.find((i) => String(i.value) === String(initialValue)) || null;
    container.innerHTML = `
      <div class="combo-wrap">
        <input type="text" class="combo-input" placeholder="${esc(placeholder)}" value="${esc(selected ? selected.label : '')}" autocomplete="off" />
        <div class="combo-dropdown hidden"></div>
      </div>`;
    const input = $('.combo-input', container);
    const dd = $('.combo-dropdown', container);

    function filterMatches(q) {
      const ql = (q || '').trim().toLowerCase();
      if (!ql) return items.slice(0, 40);
      return items.filter((i) => i.searchText.includes(ql)).slice(0, 40);
    }

    function paint(matches) {
      if (!matches.length) {
        dd.innerHTML = '<div class="combo-empty">No matching items found.</div>';
      } else {
        dd.innerHTML = matches.map((m) => `
          <div class="combo-item" data-val="${esc(m.value)}">
            <span>${esc(m.label)}</span>
            ${m.meta ? `<span class="muted sm">${esc(m.meta)}</span>` : ''}
          </div>`).join('');
        dd.querySelectorAll('.combo-item').forEach((el) => {
          el.onmousedown = (e) => {
            e.preventDefault();
            const pick = items.find((x) => String(x.value) === el.dataset.val);
            if (pick) {
              selected = pick;
              input.value = pick.label;
              dd.classList.add('hidden');
              if (onSelect) onSelect(pick.value, pick);
            }
          };
        });
      }
      dd.classList.remove('hidden');
    }

    input.onfocus = () => paint(filterMatches(input.value === (selected?.label || '') ? '' : input.value));
    input.oninput = () => {
      const matches = filterMatches(input.value);
      paint(matches);
      if (input.value.trim() === '') {
        selected = null;
        if (onSelect) onSelect('', null);
      }
    };
    input.onkeydown = (e) => {
      if (e.key === 'Enter') {
        const matches = filterMatches(input.value);
        if (matches.length >= 1) {
          e.preventDefault();
          selected = matches[0];
          input.value = selected.label;
          dd.classList.add('hidden');
          if (onSelect) onSelect(selected.value, selected);
        }
      } else if (e.key === 'Escape') {
        dd.classList.add('hidden');
      }
    };
    input.onblur = () => setTimeout(() => dd.classList.add('hidden'), 150);

    return {
      getValue: () => (selected ? selected.value : ''),
      setValue: (val) => {
        selected = items.find((i) => String(i.value) === String(val)) || null;
        input.value = selected ? selected.label : '';
      },
    };
  }

  // --- Auth & Navigation ---
  function logout() {
    state.token = null; state.user = null; state.permissions = []; state.cart = [];
    localStorage.removeItem('wms_token');
    $('#app-shell').classList.add('hidden');
    $('#login-view').classList.remove('hidden');
    $('#login-password').value = '';
  }

  function renderSidebar() {
    const allowed = NAV_DEFS.filter((n) => hasAnyPerm(n.perms));
    $('#sidebar-nav').innerHTML = allowed.map((n) => `
      <button class="nav-item ${state.activeView === n.id ? 'active' : ''}" data-view="${n.id}">
        <span class="nav-dot"></span><span>${esc(navLabel(n))}</span>
      </button>`).join('');
    $('#sidebar-nav').querySelectorAll('.nav-item').forEach((btn) => {
      btn.onclick = () => navigate(btn.dataset.view);
    });
    if (!state.activeView || !allowed.some((n) => n.id === state.activeView)) {
      state.activeView = allowed[0]?.id || 'users';
    }
  }

  async function enterApp(userData, perms) {
    state.user = userData;
    state.permissions = perms || [];
    applyDisplaySettings(
      userData.theme_preference || state.theme || 'light',
      userData.color_vision_mode || state.colorVision || 'default'
    );
    $('#user-fullname').textContent = userData.full_name || userData.username;
    $('#user-avatar').textContent = (userData.full_name || userData.username || 'U')[0].toUpperCase();
    $('#user-role-badge').textContent = userData.role;
    $('#login-view').classList.add('hidden');
    $('#app-shell').classList.remove('hidden');
    renderSidebar();
    await navigate(state.activeView);
  }

  async function navigate(viewId) {
    state.activeView = viewId;
    const def = NAV_DEFS.find((n) => n.id === viewId) || { label: viewId, subtitle: '' };
    $('#view-title').textContent = navLabel(def);
    $('#view-subtitle').textContent = def.subtitle;
    $('#topbar-actions').innerHTML = '';
    $('#view-content').innerHTML = '<div class="muted">Loading...</div>';
    renderSidebar();
    try {
      const views = {
        dashboard: renderDashboard,
        quotes: renderQuotes,
        orders: renderOrders,
        fulfillment: renderFulfillment,
        catalog: renderCatalog,
        purchasing: renderPurchasing,
        warehouse: renderWarehouse,
        auditing: renderAuditing,
        customers: renderCustomers,
        crm: renderCustomerService,
        users: renderUsers,
      };
      await views[viewId]();
    } catch (e) {
      $('#view-content').innerHTML = `<div class="alert alert-danger">${esc(e.message)}</div>`;
    }
  }

  $('#login-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    const errEl = $('#login-error');
    errEl.classList.add('hidden');
    try {
      const res = await api('/api/auth/login', {
        method: 'POST',
        body: JSON.stringify({
          username: $('#login-username').value.trim(),
          password: $('#login-password').value,
        }),
      });
      state.token = res.access_token;
      localStorage.setItem('wms_token', state.token);
      state.activeView = null;
      await enterApp(res.user, res.permissions);
    } catch (err) {
      errEl.textContent = err.message;
      errEl.classList.remove('hidden');
    }
  });
  $('#logout-btn').onclick = logout;

  // --- 1. DASHBOARD ---
  function buildMonthlySvg(rows) {
    if (!rows.length) return '<div class="muted">No sales history recorded yet.</div>';
    const w = 520, h = 210, padL = 56, padB = 34, padT = 16, padR = 16;
    const plotW = w - padL - padR, plotH = h - padT - padB;
    const maxVal = Math.max(100, ...rows.map((r) => Math.max(r.revenue, r.gross_profit)));
    const groupW = plotW / rows.length;
    const barW = Math.max(4, Math.min(22, groupW * 0.36));
    const skipLabel = Math.max(1, Math.ceil(rows.length / 10));
    const useHatch = state.colorVision !== 'default' || state.theme === 'high-contrast';
    const profitFill = useHatch ? 'url(#svg-profit-hatch)' : 'var(--chart-secondary)';
    const bars = rows.map((r, i) => {
      const x = padL + i * groupW + groupW / 2;
      const revH = (r.revenue / maxVal) * plotH;
      const profH = Math.max(0, (r.gross_profit / maxVal) * plotH);
      return `
        <rect x="${x - barW - 1}" y="${padT + plotH - revH}" width="${barW}" height="${revH}" rx="2" fill="var(--chart-primary)">
          <title>${esc(r.month)} Revenue: ${money(r.revenue)}</title>
        </rect>
        <rect x="${x + 1}" y="${padT + plotH - profH}" width="${barW}" height="${profH}" rx="2" fill="${profitFill}">
          <title>${esc(r.month)} Profit: ${money(r.gross_profit)}</title>
        </rect>
        ${i % skipLabel === 0 ? `<text x="${x}" y="${h - 12}" text-anchor="middle" font-size="9.5" fill="var(--chart-label)">${esc(r.month.slice(2))}</text>` : ''}`;
    }).join('');
    return `
      <svg class="svg-chart" viewBox="0 0 ${w} ${h}">
        <defs>
          <pattern id="svg-profit-hatch" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
            <rect width="6" height="6" fill="var(--chart-secondary)" />
            <line x1="0" y1="0" x2="0" y2="6" stroke="rgba(255,255,255,0.6)" stroke-width="2" />
          </pattern>
        </defs>
        <line x1="${padL}" y1="${padT}" x2="${padL}" y2="${padT + plotH}" stroke="var(--chart-axis)" />
        <line x1="${padL}" y1="${padT + plotH}" x2="${w - padR}" y2="${padT + plotH}" stroke="var(--chart-axis)" />
        <text x="${padL - 6}" y="${padT + 8}" text-anchor="end" font-size="10" fill="var(--chart-label)">${money(maxVal).replace('.00', '')}</text>
        <text x="${padL - 6}" y="${padT + plotH}" text-anchor="end" font-size="10" fill="var(--chart-label)">$0</text>
        ${bars}
      </svg>
      <div class="flex sm muted mt-1">
        <span><span class="legend-swatch primary"></span>Revenue</span>
        <span><span class="legend-swatch secondary ${useHatch ? 'hatched' : ''}"></span>Gross Profit</span>
      </div>`;
  }

  async function renderDashboard() {
    $('#topbar-actions').innerHTML = `
      <button class="btn btn-outline btn-sm" id="exp-kpis">Export KPIs CSV</button>
      <button class="btn btn-outline btn-sm" id="exp-cat">Export Margins CSV</button>`;
    $('#exp-kpis').onclick = () => downloadCsv('executive_kpis', 'executive_kpis.csv');
    $('#exp-cat').onclick = () => downloadCsv('margin_category', 'margin_by_category.csv');

    const [kpis, trend, catMargins, inv] = await Promise.all([
      api(`/api/analytics/executive?period=${state.dashboardPeriod}`),
      api('/api/analytics/monthly-trend'),
      api('/api/analytics/margins/category'),
      api('/api/analytics/valuation?top_n=5'),
    ]);
    const yoy = kpis.yoy_comparison || null;
    const maxCatRev = Math.max(1, ...catMargins.map((c) => c.revenue));

    $('#view-content').innerHTML = `
      ${renderPeriodBar(state.dashboardPeriod, 'data-dper', kpis.date_range)}
      <div class="kpi-grid">
        <div class="kpi-card">
          <div class="kpi-label">Total Revenue</div>
          <div class="kpi-value">${money(kpis.total_revenue)}</div>
          <div class="kpi-sub">${kpis.total_orders} orders ${yoy ? yoyChip(yoy.revenue_delta_pct) : `&middot; AOV ${money(kpis.average_order_value)}`}</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">${tip('Gross Profit', 'Revenue minus locked-in landed COGS (wholesale base cost plus freight at sale).')}</div>
          <div class="kpi-value">${money(kpis.gross_profit)}</div>
          <div class="kpi-sub">${kpis.gross_margin_pct.toFixed(1)}% margin ${yoy ? yoyChip(yoy.profit_delta_pct) : 'on landed COGS'}</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">${tip('Inventory Asset Value', 'Current on-hand units valued at wholesale base cost plus average inbound freight.')}</div>
          <div class="kpi-value">${money(kpis.inventory_asset_value)}</div>
          <div class="kpi-sub">${num(kpis.total_units_on_hand)} units &middot; ${kpis.low_stock_skus} low stock</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">${tip('Order Fill Rate', 'Share of open allocated orders that have enough physical on-hand stock to ship right now.')}</div>
          <div class="kpi-value">${kpis.order_fill_rate_pct.toFixed(1)}%</div>
          <div class="kpi-sub">${kpis.ready_to_ship_orders} ready &middot; ${kpis.awaiting_stock_orders} awaiting stock</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">${tip('Accounts Receivable', 'Total unpaid balance owed by registered credit customers across open invoices.')}</div>
          <div class="kpi-value">${money(kpis.total_receivables)}</div>
          <div class="kpi-sub">${kpis.credit_utilization_pct.toFixed(1)}% of ${money(kpis.total_credit_extended)} limit</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">Cycle Count Accuracy</div>
          <div class="kpi-value">${kpis.cycle_count_accuracy_pct.toFixed(1)}%</div>
          <div class="kpi-sub">Net variance: ${signedMoney(kpis.net_audit_variance_dollars)}</div>
        </div>
      </div>

      <div class="grid-2">
        <div class="card">
          <div class="card-header"><h3 class="card-title">Monthly Revenue &amp; Gross Profit</h3></div>
          ${buildMonthlySvg(trend)}
        </div>
        <div class="card">
          <div class="card-header"><h3 class="card-title">Gross Margin by Category</h3></div>
          ${catMargins.length ? catMargins.map((c) => `
            <div class="bar-row">
              <div class="bar-meta">
                <strong>${esc(c.label)}</strong>
                <span>${money(c.revenue)} &middot; ${c.margin_pct.toFixed(1)}% margin</span>
              </div>
              <div class="bar-bg"><div class="bar-val" style="width:${(c.revenue / maxCatRev) * 100}%"></div></div>
            </div>`).join('') : '<div class="muted">No sales records yet.</div>'}
        </div>
      </div>

      <div class="grid-2">
        <div class="card">
          <div class="card-header"><h3 class="card-title">Top Revenue Movers</h3></div>
          <div class="table-wrap"><table>
            <thead><tr><th>SKU</th><th>Product</th><th class="text-right">Sold</th><th class="text-right">Revenue</th><th class="text-right">Profit</th></tr></thead>
            <tbody>${inv.top_movers.length ? inv.top_movers.map((m) => `
              <tr><td>#${m.product_id}</td><td>${esc(m.product_name)}</td><td class="text-right">${num(m.units_sold)}</td><td class="text-right">${money(m.revenue)}</td><td class="text-right">${money(m.gross_profit)}</td></tr>`).join('')
              : '<tr><td colspan="5" class="muted">None recorded.</td></tr>'}</tbody>
          </table></div>
        </div>
        <div class="card">
          <div class="card-header"><h3 class="card-title">Backorder &amp; Dead Stock Watch</h3></div>
          <div class="table-wrap"><table>
            <thead><tr><th>Type</th><th>SKU</th><th>Product</th><th class="text-right">Detail</th></tr></thead>
            <tbody>
              ${inv.backorder_exposure.slice(0, 5).map((b) => `<tr><td>${statusBadge('BACKORDERED')}</td><td>#${b.product_id}</td><td>${esc(b.product_name)}</td><td class="text-right">Deficit ${b.deficit} (ETA ${esc(b.restock_date || 'TBD')})</td></tr>`).join('')}
              ${inv.dead_stock.slice(0, 5).map((d) => `<tr><td><span class="badge badge-slate">DEAD STOCK</span></td><td>#${d.product_id}</td><td>${esc(d.product_name)}</td><td class="text-right">${d.on_hand} on hand (${money(d.landed_value)})</td></tr>`).join('')}
              ${!inv.backorder_exposure.length && !inv.dead_stock.length ? '<tr><td colspan="4" class="muted">No alerts.</td></tr>' : ''}
            </tbody>
          </table></div>
        </div>
      </div>`;

    $('#view-content').querySelectorAll('[data-dper]').forEach((b) => {
      b.onclick = () => { state.dashboardPeriod = b.dataset.dper; renderDashboard(); };
    });
  }

  // --- 2. QUOTE & CART BUILDER ---
  const ESTIMATOR_FIELDS = {
    siding: [
      ['windows', 'Windows'], ['doors', 'Doors'],
      ['foundation_ft', 'Foundation Linear Ft'], ['gable_width', 'Gable Base Width (ft)'],
      ['outside_corners', 'Outside Corners'], ['inside_corners', 'Inside Corners'],
      ['total_wall_sqft', 'Total Wall Sq Ft'],
    ],
    roofing: [
      ['ridges_ft', 'Ridges (ft)'], ['eaves_ft', 'Eaves (ft)'],
      ['rakes_ft', 'Rakes (ft)'], ['valleys_ft', 'Valleys (ft)'],
      ['total_sqft', 'Roof Deck Sq Ft'],
    ],
    sheetrock: [['total_sqft', 'Total Sq Ft']],
    insulation: [['total_sqft', 'Total Sq Ft']],
  };

  async function renderQuotes() {
    const [products, custList] = await Promise.all([
      api('/api/catalog/products'),
      api('/api/customers'),
    ]);
    const heroes = products.filter((p) => p.sub_category_name === 'Hero');
    const prodItems = products.map((p) => ({
      value: String(p.product_id),
      label: `#${p.product_id} — ${p.product_name} (${p.sub_type})`,
      meta: `${money(p.unit_price)}/${p.unit}`,
      searchText: `${p.product_id} ${p.product_name} ${p.sub_type} ${p.brand_name} ${p.category_name}`.toLowerCase(),
      raw: p,
    }));
    const heroItems = (heroes.length ? heroes : products).map((p) => ({
      value: String(p.product_id),
      label: `#${p.product_id} — ${p.brand_name} ${p.product_name} (${p.sub_type})`,
      meta: p.category_name,
      searchText: `${p.product_id} ${p.product_name} ${p.sub_type} ${p.brand_name} ${p.category_name}`.toLowerCase(),
      raw: p,
    }));
    const custItems = [
      { value: '', label: 'Guest Checkout (Account #0)', meta: 'No credit check', searchText: '0 guest checkout walk-in' },
      ...custList.map((c) => ({
        value: String(c.account_number),
        label: `#${c.account_number} — ${c.customer_name}`,
        meta: `Avail ${money(c.available_credit)}`,
        searchText: `${c.account_number} ${c.customer_name}`.toLowerCase(),
      })),
    ];

    let selectedSoloUom = null;
    let selectedSoloProduct = products[0] || null;
    let selectedPkgProduct = (heroes.length ? heroes : products)[0] || null;

    $('#view-content').innerHTML = `
      <div class="grid-cart">
        <div>
          <div class="card">
            <h3 class="card-title mb-1">Add Standalone SKU</h3>
            <div class="form-group">
              <label>Product # or Description</label>
              <div id="q-solo-combo"></div>
            </div>
            <div class="form-group">
              <label id="q-solo-qty-label">Quantity (${esc(selectedSoloProduct?.unit || 'Unit')})</label>
              <div class="form-row">
                <input id="q-solo-qty" type="number" min="0.01" step="any" value="1" style="max-width:160px;" />
              </div>
              <div id="q-solo-uom-strip" class="uom-strip"></div>
              <div id="q-solo-uom-note" class="sm muted mt-1"></div>
            </div>
            <button id="q-add-solo" class="btn btn-outline">Add Line to Cart</button>
          </div>

          <div class="card">
            <h3 class="card-title mb-1">Add Estimated Job Package (Kit / Estimator)</h3>
            <div class="form-group">
              <label>Main / Hero Product # or Description</label>
              <div id="q-pkg-combo"></div>
            </div>
            <div class="form-group">
              <label>Calculation Mode</label>
              <select id="q-pkg-mode">
                <option value="1">1 — Standard BOM Kit (auto-adds accessories by ratio)</option>
                <option value="2">2 — Site-Specific Estimator (job measurements)</option>
                <option value="3">3 — Custom Accessories (enter exact add-on counts)</option>
                <option value="4">4 — Main Item Only (no accessories)</option>
              </select>
            </div>
            <div id="q-pkg-extra"></div>
            <button id="q-add-pkg" class="btn btn-primary mt-1">Build &amp; Add Package</button>
          </div>
        </div>

        <div class="card">
          <div class="card-header">
            <h3 class="card-title">Active Order Cart</h3>
            <button id="q-clear-cart" class="btn btn-outline btn-sm">Clear</button>
          </div>
          <div class="form-group">
            <label>Customer Account # or Name</label>
            <div id="q-cust-combo"></div>
          </div>
          <div class="form-group">
            <label for="q-ship-addr">Delivery / Job-Site Address</label>
            <select id="q-ship-addr">
              <option value="">Will-Call / Counter Pickup</option>
            </select>
          </div>
          <div id="q-cart-warnings"></div>
          <div class="table-wrap" id="q-cart-table"></div>
          <div class="flex-between mt-2">
            <div><span class="muted">Grand Total:</span> <strong style="font-size:20px;" id="q-cart-total">$0.00</strong></div>
            <button id="q-submit-order" class="btn btn-success">Submit Order</button>
          </div>
        </div>
      </div>`;

    function renderSoloUom() {
      const strip = $('#q-solo-uom-strip');
      const note = $('#q-solo-uom-note');
      if (!selectedSoloProduct) {
        strip.innerHTML = ''; note.textContent = ''; return;
      }
      const options = selectedSoloProduct.uom_options || [{ unit: selectedSoloProduct.unit, allowed: true, conversion_to_base: 1.0, reason: '' }];
      if (!selectedSoloUom || !options.some((o) => o.unit === selectedSoloUom.unit && o.allowed)) {
        selectedSoloUom = options.find((o) => o.allowed) || options[0];
      }
      $('#q-solo-qty-label').textContent = `Quantity (${selectedSoloUom.unit})`;
      strip.innerHTML = options.map((o) => `
        <button type="button" class="uom-pill ${o.allowed ? (selectedSoloUom.unit === o.unit ? 'active' : '') : 'disabled'}"
                data-uom="${esc(o.unit)}" ${o.allowed ? '' : 'disabled'} title="${esc(o.reason || (o.allowed ? 'Allowed selling unit' : 'Not permitted'))}">
          ${esc(o.unit)}${o.allowed ? '' : ' &times;'}
        </button>`).join('');
      const qtyVal = Number($('#q-solo-qty').value || 0);
      const baseQty = qtyVal * Number(selectedSoloUom.conversion_to_base || 1);
      const disallowedMsgs = options.filter((o) => !o.allowed).map((o) => `${o.unit}: ${o.reason}`).join(' | ');
      note.innerHTML = (selectedSoloUom.conversion_to_base !== 1
        ? `Converts to <strong>${baseQty}</strong> base unit(s) of ${esc(selectedSoloProduct.unit)}. `
        : '') + (disallowedMsgs ? `<span class="muted">Unavailable — ${esc(disallowedMsgs)}</span>` : '');

      strip.querySelectorAll('.uom-pill:not(.disabled)').forEach((btn) => {
        btn.onclick = () => {
          selectedSoloUom = options.find((o) => o.unit === btn.dataset.uom);
          renderSoloUom();
        };
      });
    }

    const soloCombo = createSearchSelect({
      container: $('#q-solo-combo'),
      items: prodItems,
      placeholder: 'Type SKU # or product description (e.g. "siding")...',
      initialValue: selectedSoloProduct ? String(selectedSoloProduct.product_id) : '',
      onSelect: (val, pick) => {
        selectedSoloProduct = pick ? pick.raw : null;
        selectedSoloUom = null;
        renderSoloUom();
      },
    });
    const pkgCombo = createSearchSelect({
      container: $('#q-pkg-combo'),
      items: heroItems,
      placeholder: 'Type Hero SKU # or name...',
      initialValue: selectedPkgProduct ? String(selectedPkgProduct.product_id) : '',
      onSelect: (val, pick) => {
        selectedPkgProduct = pick ? pick.raw : null;
        refreshPkgExtra();
      },
    });
    const custCombo = createSearchSelect({
      container: $('#q-cust-combo'),
      items: custItems,
      placeholder: 'Type account # or customer name (blank for Guest)...',
      initialValue: '',
      onSelect: async (val) => {
        const sel = $('#q-ship-addr');
        if (!sel) return;
        sel.innerHTML = '<option value="">Will-Call / Counter Pickup</option>';
        if (!val) return;
        try {
          const addrs = await api(`/api/customers/${val}/addresses?address_type=DELIVERY`);
          addrs.forEach((a) => {
            const opt = document.createElement('option');
            opt.value = String(a.address_id);
            opt.textContent = `${a.formatted}${a.is_default ? ' [Default]' : ''}`;
            if (a.is_default) opt.selected = true;
            sel.appendChild(opt);
          });
        } catch {}
      },
    });

    $('#q-solo-qty').oninput = renderSoloUom;

    async function refreshPkgExtra() {
      const pid = pkgCombo.getValue();
      const mode = $('#q-pkg-mode').value;
      const optCat = (selectedPkgProduct?.category_name || '').toLowerCase();
      let colorHtml = '';
      if (mode !== '4' && pid) {
        try {
          const info = await api(`/api/quotes/products/${pid}/colors`);
          if (info.matching_rule === 'Optional' && info.colors.length) {
            colorHtml = `<div class="form-group"><label>Accessory Color / Sub-Type (Hero: ${esc(info.hero_sub_type)})</label>
              <select id="q-pkg-color"><option value="">Match Hero (${esc(info.hero_sub_type)})</option>
              ${info.colors.map((c) => `<option value="${esc(c)}">${esc(c)}</option>`).join('')}</select></div>`;
          }
        } catch {}
      }
      if (mode === '2') {
        const fields = ESTIMATOR_FIELDS[optCat];
        if (!fields) {
          $('#q-pkg-extra').innerHTML = `<div class="alert alert-warning">No site estimator registered for category '${esc(optCat)}'. Use Mode 1, 3, or 4.</div>`;
        } else {
          $('#q-pkg-extra').innerHTML = `${colorHtml}<div class="form-row">${fields.map(([k, lbl]) => `
            <div class="form-group"><label>${esc(lbl)}</label><input type="number" min="0" step="any" data-spec="${k}" value="0" /></div>`).join('')}</div>`;
        }
      } else if (mode === '3') {
        const accs = pid ? await api(`/api/quotes/products/${pid}/accessories`) : [];
        $('#q-pkg-extra').innerHTML = `${colorHtml}
          <div class="form-group" style="max-width:180px;"><label>Main Item Qty (${esc(selectedPkgProduct?.unit || 'Unit')})</label><input id="q-pkg-qty" type="number" min="1" step="any" value="10" /></div>
          <div class="sm muted mb-1">Enter exact quantities for any compatible accessories below:</div>
          ${accs.length ? `<div class="table-wrap"><table><thead><tr><th>Accessory</th><th class="text-right">Avail</th><th class="text-right">Qty</th></tr></thead>
            <tbody>${accs.map((a) => `<tr><td>#${a.product_id} ${esc(a.product_name)} <span class="sm muted">(${esc(a.sub_type)})</span></td><td class="text-right">${a.available}</td>
            <td class="text-right" style="width:90px;"><input type="number" min="0" step="1" value="0" data-customacc="${a.product_id}" /></td></tr>`).join('')}</tbody></table></div>`
            : '<div class="muted sm">No compatible accessories found for this SKU.</div>'}`;
      } else {
        $('#q-pkg-extra').innerHTML = `${colorHtml}<div class="form-group" style="max-width:180px;"><label>Main Item Qty (${esc(selectedPkgProduct?.unit || 'Unit')})</label><input id="q-pkg-qty" type="number" min="1" step="any" value="10" /></div>`;
      }
    }

    function addLineToLocalCart(line) {
      const pid = Number(line.id ?? line.product_id);
      const qty = Number(line.quantity);
      const existing = state.cart.find((c) => c.product_id === pid);
      if (existing) {
        existing.quantity += qty;
        if (line.package_label && !existing.package_label.includes(line.package_label)) {
          existing.package_label += `, ${line.package_label}`;
        }
      } else {
        state.cart.push({
          product_id: pid,
          name: line.name,
          sub_type: line.sub_type || '',
          unit: line.unit || '',
          price: Number(line.price ?? line.unit_price ?? 0),
          quantity: qty,
          package_label: line.package_label || 'Standalone',
        });
      }
    }

    async function renderCart() {
      const total = state.cart.reduce((acc, l) => acc + l.price * l.quantity, 0);
      $('#q-cart-total').textContent = money(total);
      if (!state.cart.length) {
        $('#q-cart-warnings').innerHTML = '';
        $('#q-cart-table').innerHTML = '<div class="muted">Cart is empty. Add a SKU or job package to begin.</div>';
        return;
      }
      $('#q-cart-table').innerHTML = `
        <table>
          <thead><tr><th>Item</th><th class="text-right">Qty</th><th class="text-right">Total</th><th></th></tr></thead>
          <tbody>${state.cart.map((l, idx) => `
            <tr>
              <td><strong>#${l.product_id} ${esc(l.name)}</strong><div class="sm muted">${esc(l.package_label)} &middot; ${money(l.price)}/${esc(l.unit)}</div></td>
              <td class="text-right" style="width:90px;"><input type="number" min="0" step="any" value="${l.quantity}" data-edit="${idx}" /></td>
              <td class="text-right">${money(l.price * l.quantity)}</td>
              <td><button class="btn btn-outline btn-sm" data-rm="${idx}">&times;</button></td>
            </tr>`).join('')}</tbody>
        </table>`;
      $('#q-cart-table').querySelectorAll('[data-edit]').forEach((inp) => {
        inp.onchange = () => {
          const i = Number(inp.dataset.edit);
          const v = Number(inp.value);
          if (v <= 0) state.cart.splice(i, 1); else state.cart[i].quantity = v;
          renderCart();
        };
      });
      $('#q-cart-table').querySelectorAll('[data-rm]').forEach((btn) => {
        btn.onclick = () => { state.cart.splice(Number(btn.dataset.rm), 1); renderCart(); };
      });
      try {
        const f = await api('/api/quotes/feasibility', {
          method: 'POST',
          body: JSON.stringify({ items: state.cart.map((l) => ({ product_id: l.product_id, quantity: l.quantity, package_label: l.package_label })) }),
        });
        const cls = f.is_possible ? (f.status === 'DELAY REQUIRED' ? 'alert-warning' : 'alert-info') : 'alert-danger';
        $('#q-cart-warnings').innerHTML = (f.warnings.length || !f.is_possible || f.status === 'DELAY REQUIRED')
          ? `<div class="alert ${cls}"><strong>${esc(f.status)}</strong>${f.order_date ? ` (Earliest: ${esc(f.order_date)})` : ''}${f.warnings.map((w) => `<div class="sm">${esc(w)}</div>`).join('')}</div>`
          : '';
      } catch {}
    }

    $('#q-pkg-mode').onchange = refreshPkgExtra;
    $('#q-clear-cart').onclick = () => { state.cart = []; renderCart(); };
    $('#q-add-solo').onclick = () => {
      const pid = Number(soloCombo.getValue());
      const rawQty = Number($('#q-solo-qty').value);
      const prod = products.find((p) => p.product_id === pid);
      if (!prod || rawQty <= 0) return toast('Select a product and enter a positive quantity.', 'error');
      const conv = selectedSoloUom ? Number(selectedSoloUom.conversion_to_base || 1) : 1;
      const baseQty = rawQty * conv;
      addLineToLocalCart({
        id: prod.product_id, name: prod.product_name, sub_type: prod.sub_type,
        unit: prod.unit, price: prod.unit_price, quantity: baseQty, package_label: 'Standalone',
      });
      renderCart();
      toast(`Added ${baseQty} ${prod.unit}(s) of ${prod.product_name} to cart.`);
    };
    $('#q-add-pkg').onclick = async () => {
      const pid = Number(pkgCombo.getValue());
      const mode = Number($('#q-pkg-mode').value);
      const color = $('#q-pkg-color')?.value || null;
      if (!pid) return toast('Select a main / hero product first.', 'error');
      const body = { product_id: pid, mode, accessory_sub_type: color };
      if (mode === 2) {
        const specs = {};
        $('#q-pkg-extra').querySelectorAll('[data-spec]').forEach((el) => { specs[el.dataset.spec] = Number(el.value || 0); });
        body.site_specs = specs;
      } else if (mode === 3) {
        body.hero_qty = Number($('#q-pkg-qty').value || 0);
        const customCounts = {};
        $('#q-pkg-extra').querySelectorAll('[data-customacc]').forEach((el) => {
          const v = Number(el.value || 0);
          if (v > 0) customCounts[el.dataset.customacc] = v;
        });
        body.custom_counts = customCounts;
      } else {
        body.hero_qty = Number($('#q-pkg-qty').value || 0);
      }
      try {
        const res = await api('/api/quotes/package', { method: 'POST', body: JSON.stringify(body) });
        res.lines.forEach(addLineToLocalCart);
        renderCart();
        toast(`Added ${res.lines.length} package line(s).`);
      } catch (e) { toast(e.message, 'error'); }
    };

    async function doCheckout(allowPush) {
      const acctVal = custCombo.getValue();
      const addrVal = $('#q-ship-addr')?.value || '';
      const res = await api('/api/orders', {
        method: 'POST',
        body: JSON.stringify({
          items: state.cart.map((l) => ({ product_id: l.product_id, quantity: l.quantity, package_label: l.package_label })),
          account_number: acctVal ? Number(acctVal) : null,
          allow_push_date: allowPush,
          ship_to_address_id: addrVal ? Number(addrVal) : null,
        }),
      });
      state.cart = [];
      await renderCart();
      toast(`Invoice #${res.invoice_number} submitted!`);
      showInvoiceModal(res.invoice_number);
    }

    $('#q-submit-order').onclick = async () => {
      if (!state.cart.length) return toast('Add at least one line item first.', 'error');
      try {
        await doCheckout(false);
      } catch (err) {
        if (err.status === 409) {
          if (confirm(`${err.message}\n\nReserve incoming stock and push the order date?`)) {
            try { await doCheckout(true); } catch (e2) { toast(e2.message, 'error'); }
          }
        } else {
          toast(err.message, 'error');
        }
      }
    };

    renderSoloUom();
    await refreshPkgExtra();
    await renderCart();
  }

  async function showInvoiceModal(invNum) {
    const data = await api(`/api/orders/${invNum}`);
    const h = data.header;
    openModal(`Invoice #${h.invoice_number}`, `
      <div class="flex-between mb-2">
        <div>
          <div><strong>Customer:</strong> ${esc(h.customer_name || 'GUEST')}</div>
          ${h.ship_to_address ? `<div class="sm"><strong>Ship To:</strong> ${esc(h.ship_to_address)}</div>` : ''}
          <div class="sm muted">Date: ${esc(h.date)} ${h.shipped_date ? `| Shipped: ${esc(h.shipped_date)}` : ''} | Entered By: ${esc(h.created_by || 'system')}</div>
        </div>
        <div>${statusBadge(h.order_status)}</div>
      </div>
      <table>
        <thead><tr><th>Item</th><th class="text-right">Qty</th><th class="text-right">Line Total</th></tr></thead>
        <tbody>${data.lines.map((l) => `<tr><td>${esc(l.brand)} ${esc(l.name)}</td><td class="text-right">${l.quantity} ${esc(l.unit)}</td><td class="text-right">${money(l.line_total)}</td></tr>`).join('')}</tbody>
      </table>
      <div class="flex-between mt-2">
        <button class="btn btn-outline btn-sm" onclick="window.print()">Print Receipt</button>
        <strong style="font-size:17px;">Total Due: ${money(data.grand_total)}</strong>
      </div>`);
  }

  // --- 3. ORDER HISTORY ---
  async function renderOrders() {
    const canKpi = hasPerm('SALES_KPI');
    const [rows, kpis] = await Promise.all([
      api('/api/orders'),
      canKpi ? api(`/api/orders/kpis?period=${state.ordersPeriod}`) : Promise.resolve(null),
    ]);
    const kpiHtml = kpis ? `
      ${renderPeriodBar(state.ordersPeriod, 'data-oper', kpis.date_range)}
      <div class="kpi-grid">
        <div class="kpi-card"><div class="kpi-label">Orders</div><div class="kpi-value">${num(kpis.total_orders)}</div><div class="kpi-sub">${kpis.shipped_orders} shipped &middot; ${kpis.allocated_orders} allocated ${kpis.yoy_comparison ? yoyChip(kpis.yoy_comparison.orders_delta_pct) : ''}</div></div>
        <div class="kpi-card"><div class="kpi-label">Sales Revenue</div><div class="kpi-value">${money(kpis.total_revenue)}</div><div class="kpi-sub">${kpis.yoy_comparison ? yoyChip(kpis.yoy_comparison.revenue_delta_pct) : `AOV ${money(kpis.average_order_value)}`}</div></div>
        <div class="kpi-card"><div class="kpi-label">Avg Order Value</div><div class="kpi-value">${money(kpis.average_order_value)}</div><div class="kpi-sub">Excluding cancelled orders</div></div>
      </div>` : '';

    $('#view-content').innerHTML = `${kpiHtml}
      <div class="card">
        <div class="filter-bar">
          <input id="ord-inv-search" type="search" placeholder="Search Invoice #..." />
          <input id="ord-cust-search" type="search" placeholder="Filter by Customer..." />
          <select id="ord-status-filter">
            <option value="ALL">All Statuses</option>
            <option value="ALLOCATED">ALLOCATED</option>
            <option value="SHIPPED">SHIPPED</option>
            <option value="CANCELLED">CANCELLED</option>
          </select>
          <span id="ord-count" class="muted sm"></span>
        </div>
        <div class="table-wrap"><table id="ord-table">
          <thead><tr><th>${tip('INV #', 'Unique sequential invoice / order number.')}</th><th>Date</th><th>Status</th><th>Customer</th><th class="text-right">Total</th><th></th></tr></thead>
          <tbody></tbody>
        </table></div>
      </div>`;

    const paintOrders = () => {
      const invQ = $('#ord-inv-search').value.trim().toLowerCase();
      const custQ = $('#ord-cust-search').value.trim().toLowerCase();
      const st = $('#ord-status-filter').value;
      const filtered = rows.filter((r) =>
        (!invQ || String(r.invoice_number).toLowerCase().includes(invQ)) &&
        (!custQ || String(r.customer || '').toLowerCase().includes(custQ)) &&
        (st === 'ALL' || r.status === st)
      );
      $('#ord-count').textContent = `${filtered.length} of ${rows.length} order(s)`;
      $('#ord-table tbody').innerHTML = filtered.length ? filtered.map((r) => `
        <tr>
          <td><strong>#${r.invoice_number}</strong></td>
          <td>${esc(r.date)}</td>
          <td>${statusBadge(r.status)}</td>
          <td>${esc(r.customer)}</td>
          <td class="text-right">${money(r.order_total)}</td>
          <td class="text-right"><button class="btn btn-outline btn-sm" data-inv="${r.invoice_number}">View</button></td>
        </tr>`).join('') : '<tr><td colspan="6" class="muted">No matching orders found.</td></tr>';
      $('#ord-table').querySelectorAll('[data-inv]').forEach((b) => {
        b.onclick = () => showInvoiceModal(b.dataset.inv);
      });
    };
    paintOrders();
    $('#ord-inv-search').oninput = paintOrders;
    $('#ord-cust-search').oninput = paintOrders;
    $('#ord-status-filter').onchange = paintOrders;
    $('#view-content').querySelectorAll('[data-oper]').forEach((b) => {
      b.onclick = () => { state.ordersPeriod = b.dataset.oper; renderOrders(); };
    });
  }

  // --- 4. FULFILLMENT ---
  async function renderFulfillment() {
    const rows = await api('/api/fulfillment/open');
    $('#view-content').innerHTML = `
      <div class="card">
        <div class="card-header"><h3 class="card-title">Open Allocated Orders (${rows.length})</h3></div>
        <div class="table-wrap"><table>
          <thead><tr><th>${tip('INV #', 'Unique invoice number awaiting warehouse picking and truck loading.')}</th><th>Target Date</th><th>Customer</th><th class="text-right">Items</th><th class="text-right">Total</th><th>${tip('Readiness', 'READY TO SHIP means every line has enough physical stock on hand; AWAITING STOCK is waiting on incoming POs.')}</th><th>Actions</th></tr></thead>
          <tbody>${rows.length ? rows.map((r) => `
            <tr>
              <td><strong>#${r.invoice_number}</strong></td>
              <td>${esc(r.order_date)}</td>
              <td>${esc(r.customer)}</td>
              <td class="text-right">${r.item_count}</td>
              <td class="text-right">${money(r.order_total)}</td>
              <td>${r.is_ready ? '<span class="badge badge-emerald">READY TO SHIP</span>' : '<span class="badge badge-amber">AWAITING STOCK</span>'}</td>
              <td class="flex">
                <button class="btn btn-outline btn-sm" data-pick="${r.invoice_number}">Pick Ticket</button>
                <button class="btn btn-success btn-sm" data-ship="${r.invoice_number}">Ship</button>
                <button class="btn btn-danger btn-sm" data-cancel="${r.invoice_number}">Cancel</button>
              </td>
            </tr>`).join('') : '<tr><td colspan="7" class="muted">No open allocated orders awaiting fulfillment.</td></tr>'}</tbody>
        </table></div>
      </div>`;
    $('#view-content').querySelectorAll('[data-pick]').forEach((b) => {
      b.onclick = async () => {
        const data = await api(`/api/fulfillment/${b.dataset.pick}/pick-ticket`);
        openModal(`Pick Ticket — INV #${data.header.invoice_number}`, `
          <div class="mb-2 sm muted">Customer: <strong>${esc(data.header.customer_name)}</strong> | Target Date: ${esc(data.header.order_date)}${data.header.customer_phone ? ` | Phone: ${esc(data.header.customer_phone)}` : ''}</div>
          ${data.header.ship_to_address ? `<div class="alert alert-info"><strong>Ship To:</strong> ${esc(data.header.ship_to_address)}</div>` : ''}
          <table>
            <thead><tr><th>${tip('Bin Barcode', 'Unique physical rack coordinate (Building-Floor-Room-Aisle-Rack-Level) sorted in walking order.')}</th><th>SKU</th><th>Item</th><th class="text-right">${tip('Pick Qty', 'Exact quantity to pull from warehouse racks for this invoice.')}</th><th>Check</th></tr></thead>
            <tbody>${data.lines.map((l) => `
              <tr>
                <td><code>${esc(l.barcode || '[UNSLOTTED]')}</code></td>
                <td>#${l.product_id}</td>
                <td>${esc(l.brand_name)} ${esc(l.product_name)}</td>
                <td class="text-right">${l.qty_to_pick} ${esc(l.unit)}</td>
                <td>${l.quantity_on_hand >= l.qty_to_pick ? statusBadge('OK') : `<span class="badge badge-rose">SHORT (${l.quantity_on_hand})</span>`}</td>
              </tr>`).join('')}</tbody>
          </table>
          <div class="mt-2 text-right"><button class="btn btn-outline btn-sm" onclick="window.print()">Print Pick Ticket</button></div>`);
      };
    });
    $('#view-content').querySelectorAll('[data-ship]').forEach((b) => {
      b.onclick = async () => {
        try { await api(`/api/fulfillment/${b.dataset.ship}/ship`, { method: 'POST' }); toast(`Invoice #${b.dataset.ship} shipped!`); renderFulfillment(); }
        catch (e) { toast(e.message, 'error'); }
      };
    });
    $('#view-content').querySelectorAll('[data-cancel]').forEach((b) => {
      b.onclick = async () => {
        if (!confirm(`Cancel allocated Invoice #${b.dataset.cancel}?`)) return;
        try { await api(`/api/fulfillment/${b.dataset.cancel}/cancel`, { method: 'POST' }); toast(`Invoice #${b.dataset.cancel} cancelled.`); renderFulfillment(); }
        catch (e) { toast(e.message, 'error'); }
      };
    });
  }

  // --- 5. CATALOG & KITS ---
  async function renderCatalog() {
    const canEdit = hasPerm('INVENTORY_MANAGE');
    const canPrice = hasPerm('PRICING_MANAGE');
    $('#topbar-actions').innerHTML = canEdit ? `<button class="btn btn-primary btn-sm" id="cat-add-btn">+ New Product</button>` : '';

    const tabsHtml = `
      <div class="tabs">
        <button class="tab-btn ${state.catalogTab === 'products' ? 'active' : ''}" data-tab="products">Products</button>
        <button class="tab-btn ${state.catalogTab === 'kits' ? 'active' : ''}" data-tab="kits">Kit / BOM Rules</button>
      </div>`;

    if (state.catalogTab === 'kits') {
      const data = await api('/api/catalog/kit-rules');
      $('#view-content').innerHTML = `${tabsHtml}
        <div class="explainer-box">
          <strong>What is a BOM (Bill of Materials)?</strong> A BOM is the automatic "recipe" of required accessories bundled with a main ("Hero") product when quoting in <strong>Mode 1 — Standard BOM Kit</strong>.<br/>
          <strong>Example:</strong> If <code>Siding → J-Channel</code> has a multiplier of <code>0.50</code>, quoting <strong>10 Squares</strong> of Siding automatically adds <strong>5 pieces</strong> of J-Channel (rounded up to whole units).<br/>
          <strong>Color / Sub-Type Matching Policies:</strong>
          <strong>Required</strong> = accessories must match the main item's color/spec (or be Universal);
          <strong>Optional</strong> = shows a contrasting color dropdown in Quote &amp; Cart (e.g., white siding with black trim);
          <strong>Ignore</strong> = color/spec doesn't apply (e.g., insulation or universal fasteners).
        </div>
        <div class="grid-2">
          <div class="card">
            <div class="card-header"><h3 class="card-title">Accessory BOM Ratios</h3></div>
            <div class="table-wrap"><table>
              <thead><tr><th>Category</th><th>Required Accessory</th><th class="text-right">${tip('Multiplier', 'Units of this accessory automatically added per 1 main/hero unit in Standard BOM Kit quotes.')}</th>${canEdit ? '<th></th>' : ''}</tr></thead>
              <tbody>${data.kit_rules.map((r) => `
                <tr><td>${esc(r.category)}</td><td>${esc(r.required_accessory)}</td><td class="text-right">${Number(r.quantity_multiplier).toFixed(2)}</td>
                ${canEdit ? `<td><button class="btn btn-outline btn-sm" data-delkit="${esc(r.category)}||${esc(r.required_accessory)}">Delete</button></td>` : ''}</tr>`).join('') || '<tr><td colspan="4" class="muted">No rules configured.</td></tr>'}</tbody>
            </table></div>
            ${canEdit ? `
              <hr style="border:none;border-top:1px solid var(--border);margin:16px 0;" />
              <form id="kit-form" class="form-row">
                <input name="category" placeholder="Category" required />
                <input name="required_accessory" placeholder="Accessory" required />
                <input name="quantity_multiplier" type="number" step="0.01" min="0.01" placeholder="Mult" required />
                <button class="btn btn-primary btn-sm" type="submit">Save Ratio</button>
              </form>` : ''}
          </div>
          <div class="card">
            <h3 class="card-title mb-1">Matching Policies &amp; Estimators</h3>
            <table>
              <thead><tr><th>Category</th><th>${tip('Policy', 'Required = accessories must match main item color/spec; Optional = allows contrast; Ignore = universal.')}</th><th>${tip('Site Estimator', 'Indicates whether a Mode 2 measurement-based calculator is registered for this category.')}</th></tr></thead>
              <tbody>${Object.entries(data.matching_rules).map(([cat, pol]) => `
                <tr><td>${esc(cat)}</td><td>${statusBadge(pol)}</td><td>${data.estimators.includes(cat) ? statusBadge('ACTIVE') : '<span class="muted">BOM/Custom</span>'}</td></tr>`).join('')}</tbody>
            </table>
            ${canEdit ? `
              <hr style="border:none;border-top:1px solid var(--border);margin:16px 0;" />
              <form id="match-form" class="form-row">
                <input name="category" placeholder="Category" required />
                <select name="color_matching_type">
                  <option value="Required">Required</option>
                  <option value="Optional">Optional</option>
                  <option value="Ignore">Ignore</option>
                </select>
                <button class="btn btn-outline btn-sm" type="submit">Update Policy</button>
              </form>` : ''}
          </div>
        </div>`;
      if (canEdit) {
        $('#kit-form').onsubmit = async (e) => {
          e.preventDefault();
          const fd = new FormData(e.target);
          try {
            await api('/api/catalog/kit-rules', { method: 'POST', body: JSON.stringify({ category: fd.get('category'), required_accessory: fd.get('required_accessory'), quantity_multiplier: Number(fd.get('quantity_multiplier')) }) });
            toast('BOM ratio saved.'); renderCatalog();
          } catch (err) { toast(err.message, 'error'); }
        };
        $('#match-form').onsubmit = async (e) => {
          e.preventDefault();
          const fd = new FormData(e.target);
          try {
            await api('/api/catalog/matching-rules', { method: 'PUT', body: JSON.stringify({ category: fd.get('category'), color_matching_type: fd.get('color_matching_type') }) });
            toast('Matching policy updated.'); renderCatalog();
          } catch (err) { toast(err.message, 'error'); }
        };
        $('#view-content').querySelectorAll('[data-delkit]').forEach((b) => {
          b.onclick = async () => {
            const [category, required_accessory] = b.dataset.delkit.split('||');
            try { await api('/api/catalog/kit-rules', { method: 'DELETE', body: JSON.stringify({ category, required_accessory }) }); toast('Rule removed.'); renderCatalog(); }
            catch (err) { toast(err.message, 'error'); }
          };
        });
      }
    } else {
      const [products, hier] = await Promise.all([api('/api/catalog/products'), api('/api/catalog/hierarchy')]);
      const PAGE_SIZE = 50;
      $('#view-content').innerHTML = `${tabsHtml}
        <div class="card">
          <div class="flex-between mb-2">
            <input id="cat-search" type="search" placeholder="Search SKU, name, brand, category..." style="max-width:320px;" />
            <span id="cat-meta" class="muted sm"></span>
          </div>
          <div class="table-wrap"><table id="cat-table">
            <thead><tr><th>${tip('SKU', 'Unique catalog Stock Keeping Unit identifier.')}</th><th>Category</th><th>Brand</th><th>Product</th><th class="text-right">Price</th><th class="text-right">${tip('Landed Cost', 'Wholesale base cost plus moving-average inbound freight cost per unit.')}</th><th class="text-right">${tip('OnHand / Avail / Incom', 'On-Hand = physical floor stock; Available = On-Hand minus Allocated orders; Incoming = units on open/partial POs.')}</th><th>Actions</th></tr></thead>
            <tbody></tbody>
          </table></div>
          <div id="cat-pager" class="flex-between mt-2"></div>
        </div>`;

      const paint = (q = '') => {
        const ql = q.toLowerCase();
        const filtered = products.filter((p) => !ql || `${p.product_id} ${p.product_name} ${p.sub_type} ${p.brand_name} ${p.category_name}`.toLowerCase().includes(ql));
        const totalPages = Math.max(1, Math.ceil(filtered.length / PAGE_SIZE));
        if (state.catalogPage > totalPages) state.catalogPage = totalPages;
        if (state.catalogPage < 1) state.catalogPage = 1;
        const start = (state.catalogPage - 1) * PAGE_SIZE;
        const pageRows = filtered.slice(start, start + PAGE_SIZE);
        const showFrom = filtered.length ? start + 1 : 0;
        const showTo = start + pageRows.length;
        $('#cat-meta').textContent = `Showing ${showFrom}-${showTo} of ${filtered.length} SKU(s) · ${canPrice ? 'Pricing unlocked (Manager/Admin)' : 'Pricing read-only'}`;

        $('#cat-table tbody').innerHTML = pageRows.length ? pageRows.map((p) => `
          <tr>
            <td><strong>#${p.product_id}</strong></td>
            <td>${esc(p.category_name)}</td>
            <td>${esc(p.brand_name)}</td>
            <td>${esc(p.product_name)} <span class="muted sm">(${esc(p.sub_type)})</span></td>
            <td class="text-right">${money(p.unit_price)}</td>
            <td class="text-right">${money(p.landed_cost)}</td>
            <td class="text-right">${p.quantity_on_hand} / <strong>${p.available}</strong> / ${p.quantity_incoming}</td>
            <td class="flex">
              <button class="btn btn-outline btn-sm" data-pv="${p.product_id}">Vendors</button>
              ${canPrice ? `<button class="btn btn-outline btn-sm" data-price="${p.product_id}">Price</button>` : ''}
              ${canEdit ? `<button class="btn btn-outline btn-sm" data-editp="${p.product_id}">Edit</button>
              <button class="btn btn-outline btn-sm" data-cc="${p.product_id}">Count</button>
              <button class="btn btn-danger btn-sm" data-del="${p.product_id}">&times;</button>` : ''}
            </td>
          </tr>`).join('') : '<tr><td colspan="8" class="muted">No matching products found.</td></tr>';

        const pagerBtns = [];
        for (let i = 1; i <= totalPages; i++) {
          if (totalPages <= 9 || i === 1 || i === totalPages || Math.abs(i - state.catalogPage) <= 1) {
            pagerBtns.push(`<button type="button" class="btn ${i === state.catalogPage ? 'btn-primary' : 'btn-outline'} btn-sm" data-cpage="${i}">${i}</button>`);
          } else if (pagerBtns[pagerBtns.length - 1] !== '...') {
            pagerBtns.push('...');
          }
        }
        $('#cat-pager').innerHTML = totalPages > 1 ? `
          <span class="sm muted">Page ${state.catalogPage} of ${totalPages}</span>
          <div class="flex">
            <button type="button" class="btn btn-outline btn-sm" data-cpage="${state.catalogPage - 1}" ${state.catalogPage === 1 ? 'disabled' : ''}>Prev</button>
            ${pagerBtns.map((b) => b === '...' ? '<span class="muted sm">...</span>' : b).join('')}
            <button type="button" class="btn btn-outline btn-sm" data-cpage="${state.catalogPage + 1}" ${state.catalogPage === totalPages ? 'disabled' : ''}>Next</button>
          </div>` : '';
        $('#cat-pager').querySelectorAll('[data-cpage]').forEach((btn) => {
          btn.onclick = () => {
            state.catalogPage = Number(btn.dataset.cpage);
            paint($('#cat-search').value);
          };
        });
        $('#cat-table').querySelectorAll('[data-pv]').forEach((b) => {
          const p = products.find((x) => x.product_id == b.dataset.pv);
          b.onclick = () => openProductVendorsModal(p.product_id, `${p.product_name} (${p.sub_type})`, renderCatalog);
        });
        $('#cat-table').querySelectorAll('[data-price]').forEach((b) => {
          const p = products.find((x) => x.product_id == b.dataset.price);
          b.onclick = () => {
            openModal(`Pricing — #${p.product_id} ${p.product_name}`, `
              <form id="price-form">
                <div class="form-row">
                  <div class="form-group"><label>Unit Price ($)</label><input name="unit_price" type="number" step="0.01" min="0" value="${p.unit_price}" required /></div>
                  <div class="form-group"><label>Base Cost ($)</label><input name="base_cost" type="number" step="0.01" min="0" value="${p.base_cost}" required /></div>
                </div>
                <div class="form-group"><label>Reason for Change (logged in Change Audit Trail)</label><input name="reason" placeholder="e.g. Supplier cost increase, promo adjustment" /></div>
                <button class="btn btn-primary" type="submit">Update Pricing</button>
              </form>`);
            $('#price-form').onsubmit = async (e) => {
              e.preventDefault();
              const fd = new FormData(e.target);
              try {
                await api(`/api/catalog/products/${p.product_id}/pricing`, { method: 'PATCH', body: JSON.stringify({ unit_price: Number(fd.get('unit_price')), base_cost: Number(fd.get('base_cost')), reason: fd.get('reason') || null }) });
                closeModal(); toast('Pricing updated.'); renderCatalog();
              } catch (err) { toast(err.message, 'error'); }
            };
          };
        });
        $('#cat-table').querySelectorAll('[data-editp]').forEach((b) => {
          const p = products.find((x) => x.product_id == b.dataset.editp);
          b.onclick = () => {
            openModal(`Edit Product — #${p.product_id}`, `
              <form id="editp-form">
                <div class="form-row">
                  <div class="form-group"><label>Name</label><input name="product_name" value="${esc(p.product_name)}" required /></div>
                  <div class="form-group"><label>Sub-Type</label><input name="sub_type" value="${esc(p.sub_type)}" required /></div>
                </div>
                <div class="form-row">
                  <div class="form-group"><label>Base Unit</label><input name="unit" value="${esc(p.unit)}" required /></div>
                  <div class="form-group"><label>Allowed Units (CSV, optional)</label><input name="allowed_units" value="${esc(p.allowed_units || '')}" placeholder="e.g. Carton" /></div>
                  <div class="form-group"><label>Units / Pallet</label><input name="units_per_pallet" type="number" min="0" value="${p.units_per_pallet || 0}" /></div>
                </div>
                <button class="btn btn-primary" type="submit">Save Changes</button>
              </form>`);
            $('#editp-form').onsubmit = async (e) => {
              e.preventDefault();
              const fd = new FormData(e.target);
              try {
                await api(`/api/catalog/products/${p.product_id}`, { method: 'PUT', body: JSON.stringify({ product_name: fd.get('product_name'), sub_type: fd.get('sub_type'), unit: fd.get('unit'), allowed_units: fd.get('allowed_units'), units_per_pallet: Number(fd.get('units_per_pallet')) }) });
                closeModal(); toast('Product updated.'); renderCatalog();
              } catch (err) { toast(err.message, 'error'); }
            };
          };
        });
        $('#cat-table').querySelectorAll('[data-cc]').forEach((b) => {
          const p = products.find((x) => x.product_id == b.dataset.cc);
          b.onclick = () => {
            openModal(`Cycle Count — #${p.product_id}`, `
              <div class="sm muted mb-1">System On-Hand: ${p.quantity_on_hand} | Allocated: ${p.quantity_allocated}</div>
              <form id="cc-form">
                <div class="form-group"><label>Physical Count</label><input name="new_stock" type="number" min="0" value="${p.quantity_on_hand}" required /></div>
                <div class="form-group"><label>Reason Category</label>
                  <select name="reason_cat" required>
                    <option value="Physical Recount">Physical Recount</option>
                    <option value="Damaged / Broken">Damaged / Broken</option>
                    <option value="Found Stock / Mis-pick">Found Stock / Mis-pick</option>
                    <option value="Shrinkage / Missing">Shrinkage / Missing</option>
                    <option value="Receiving Correction">Receiving Correction</option>
                    <option value="Other">Other</option>
                  </select>
                </div>
                <div class="form-group"><label>Required Change Explanation <span class="muted sm">(logged for management audit)</span></label><input name="reason" minlength="3" placeholder="Explain why on-hand count is changing..." required /></div>
                <button class="btn btn-primary" type="submit">Save Count</button>
              </form>`);
            $('#cc-form').onsubmit = async (e) => {
              e.preventDefault();
              const fd = new FormData(e.target);
              const fullReason = `${fd.get('reason_cat')}: ${String(fd.get('reason') || '').trim()}`;
              try {
                const res = await api(`/api/logistics/cycle-count/${p.product_id}`, { method: 'POST', body: JSON.stringify({ new_stock: Number(fd.get('new_stock')), reason: fullReason, notes: fullReason }) });
                closeModal(); toast(res.message, res.below_allocated_warning ? 'info' : 'success'); renderCatalog();
              } catch (err) { toast(err.message, 'error'); }
            };
          };
        });
        $('#cat-table').querySelectorAll('[data-del]').forEach((b) => {
          b.onclick = async () => {
            if (!confirm(`Delete Product #${b.dataset.del}?`)) return;
            try { await api(`/api/catalog/products/${b.dataset.del}`, { method: 'DELETE' }); toast('Product deleted.'); renderCatalog(); }
            catch (err) { toast(err.message, 'error'); }
          };
        });
      };
      paint();
      $('#cat-search').oninput = (e) => { state.catalogPage = 1; paint(e.target.value); };

      if (canEdit) {
        $('#cat-add-btn').onclick = () => {
          openModal('Create New Product', `
            <form id="add-prod-form">
              <div class="form-row">
                <div class="form-group"><label>Brand</label><select name="brand_id">${hier.brands.map((b) => `<option value="${b.brand_id}">${esc(b.brand_name)}</option>`).join('')}</select></div>
                <div class="form-group"><label>Sub-Category</label><select name="sub_category_id">${hier.sub_categories.map((s) => `<option value="${s.sub_category_id}">${esc(s.category_name)} &gt; ${esc(s.sub_category_name)}</option>`).join('')}</select></div>
              </div>
              <div class="form-row">
                <div class="form-group"><label>Product Name</label><input name="product_name" required /></div>
                <div class="form-group"><label>Sub-Type / Color</label><input name="sub_type" required /></div>
                <div class="form-group"><label>Unit</label><input name="unit" value="PC" required /></div>
              </div>
              <div class="form-row">
                <div class="form-group"><label>Allowed Units (optional CSV)</label><input name="allowed_units" placeholder="e.g. Carton" /></div>
                <div class="form-group"><label>Price ($)</label><input name="unit_price" type="number" step="0.01" min="0" required /></div>
                <div class="form-group"><label>Base Cost ($)</label><input name="base_cost" type="number" step="0.01" min="0" value="0" /></div>
                <div class="form-group"><label>On Hand</label><input name="qty_on_hand" type="number" min="0" value="0" /></div>
                <div class="form-group"><label>Units/Pallet</label><input name="units_per_pallet" type="number" min="0" value="0" /></div>
              </div>
              <button class="btn btn-primary" type="submit">Create Product</button>
            </form>`);
          $('#add-prod-form').onsubmit = async (e) => {
            e.preventDefault();
            const fd = new FormData(e.target);
            const payload = Object.fromEntries([...fd.entries()].map(([k, v]) => [k, ['product_name','sub_type','unit','allowed_units'].includes(k) ? (v || null) : Number(v)]));
            try {
              const res = await api('/api/catalog/products', { method: 'POST', body: JSON.stringify(payload) });
              closeModal(); toast(res.message); renderCatalog();
            } catch (err) { toast(err.message, 'error'); }
          };
        };
      }
    }

    $('#view-content').querySelectorAll('.tab-btn').forEach((btn) => {
      btn.onclick = () => { state.catalogTab = btn.dataset.tab; renderCatalog(); };
    });
  }

  // --- Reusable Multi-Supplier (`product_vendors`) Modal ---
  async function openProductVendorsModal(productId, productLabel, onChanged) {
    const canManage = hasPerm('PURCHASING') || hasPerm('INVENTORY_MANAGE');
    const [vendors, hier] = await Promise.all([
      api(`/api/catalog/products/${productId}/vendors`),
      canManage ? api('/api/catalog/hierarchy') : Promise.resolve({ brands: [] }),
    ]);

    const rowsHtml = vendors.map((v) => `
      <tr>
        <td><strong>${esc(v.brand_name)}</strong>${v.vendor_sku ? `<div class="sm muted">Vendor SKU: ${esc(v.vendor_sku)}</div>` : ''}</td>
        <td>${v.is_catalog_primary ? '<span class="badge badge-indigo">Primary</span>' : '<span class="badge badge-slate">Alternate</span>'}</td>
        <td class="text-right">${money(v.vendor_cost)}</td>
        <td class="text-right">${v.lead_time_days}d</td>
        <td>${v.is_preferred ? statusBadge('PREFERRED') : '<span class="muted sm">—</span>'}</td>
        ${canManage ? `<td class="flex">
          ${!v.is_preferred ? `<button type="button" class="btn btn-outline btn-sm" data-pvpref="${v.brand_id}" data-pvcost="${v.vendor_cost}" data-pvlead="${v.lead_time_days}" data-pvsku="${esc(v.vendor_sku || '')}" data-pvnotes="${esc(v.notes || '')}">Set Preferred</button>` : ''}
          ${v.has_explicit_override ? `<button type="button" class="btn btn-danger btn-sm" data-pvdel="${v.brand_id}">Remove</button>` : ''}
        </td>` : ''}
      </tr>`).join('');

    const formHtml = canManage ? `
      <hr style="border:none;border-top:1px solid var(--border);margin:16px 0;" />
      <h4 style="margin:0 0 10px;">Add / Update Approved Supplier</h4>
      <form id="pv-form">
        <div class="form-row">
          <div class="form-group"><label>Vendor Brand</label><select name="brand_id">${hier.brands.map((b) => `<option value="${b.brand_id}">${esc(b.brand_name)}</option>`).join('')}</select></div>
          <div class="form-group"><label>Negotiated Cost ($)</label><input name="vendor_cost" type="number" step="0.01" min="0" required /></div>
          <div class="form-group"><label>Lead Time (Days)</label><input name="lead_time_days" type="number" min="0" value="14" required /></div>
        </div>
        <div class="form-row">
          <div class="form-group"><label>Vendor SKU (optional)</label><input name="vendor_sku" placeholder="e.g. SUP-1042" /></div>
          <div class="form-group"><label>Notes (optional)</label><input name="notes" placeholder="Contract / MOQ note" /></div>
        </div>
        <div class="flex-between">
          <label class="flex sm"><input type="checkbox" name="is_preferred" /> Mark as Preferred Supplier (routes auto-POs here)</label>
          <button type="submit" class="btn btn-primary btn-sm">Save Supplier</button>
        </div>
      </form>` : '';

    openModal(`Approved Suppliers — #${productId} ${productLabel}`, `
      <div class="table-wrap"><table>
        <thead><tr><th>Vendor</th><th>Type</th><th class="text-right">Cost</th><th class="text-right">Lead</th><th>Status</th>${canManage ? '<th>Actions</th>' : ''}</tr></thead>
        <tbody>${rowsHtml || '<tr><td colspan="6" class="muted">No vendors found.</td></tr>'}</tbody>
      </table></div>
      ${formHtml}`);

    if (!canManage) return;
    $('#modal-body').querySelectorAll('[data-pvpref]').forEach((btn) => {
      btn.onclick = async () => {
        try {
          const res = await api(`/api/catalog/products/${productId}/vendors`, {
            method: 'POST',
            body: JSON.stringify({
              brand_id: Number(btn.dataset.pvpref),
              vendor_cost: Number(btn.dataset.pvcost),
              lead_time_days: Number(btn.dataset.pvlead),
              vendor_sku: btn.dataset.pvsku || null,
              notes: btn.dataset.pvnotes || null,
              is_preferred: true,
            }),
          });
          toast(res.message);
          await openProductVendorsModal(productId, productLabel, onChanged);
          if (onChanged) onChanged();
        } catch (err) { toast(err.message, 'error'); }
      };
    });
    $('#modal-body').querySelectorAll('[data-pvdel]').forEach((btn) => {
      btn.onclick = async () => {
        try {
          const res = await api(`/api/catalog/products/${productId}/vendors/${btn.dataset.pvdel}`, { method: 'DELETE' });
          toast(res.message);
          await openProductVendorsModal(productId, productLabel, onChanged);
          if (onChanged) onChanged();
        } catch (err) { toast(err.message, 'error'); }
      };
    });
    $('#pv-form').onsubmit = async (e) => {
      e.preventDefault();
      const fd = new FormData(e.target);
      try {
        const res = await api(`/api/catalog/products/${productId}/vendors`, {
          method: 'POST',
          body: JSON.stringify({
            brand_id: Number(fd.get('brand_id')),
            vendor_cost: Number(fd.get('vendor_cost')),
            lead_time_days: Number(fd.get('lead_time_days')),
            vendor_sku: fd.get('vendor_sku') || null,
            notes: fd.get('notes') || null,
            is_preferred: fd.get('is_preferred') === 'on',
          }),
        });
        toast(res.message);
        await openProductVendorsModal(productId, productLabel, onChanged);
        if (onChanged) onChanged();
      } catch (err) { toast(err.message, 'error'); }
    };
  }

  // --- 6. PURCHASING ---
  async function renderPurchasing() {
    const canViewInvPo = hasPerm('PURCHASING') || hasPerm('PURCHASING_VIEW');
    const canEdit = hasPerm('PURCHASING');
    const canExpenseCreate = hasPerm('EXPENSE_PO_MANAGE') || canEdit;
    const canExpenseApprove = hasPerm('EXPENSE_PO_APPROVE');
    const canExpensePay = hasPerm('FINANCE_MANAGE');

    if (!canViewInvPo) {
      state.purchasingTab = 'expense';
    } else if (!['low-stock', 'active', 'all', 'expense'].includes(state.purchasingTab)) {
      state.purchasingTab = 'low-stock';
    }

    $('#topbar-actions').innerHTML = `
      ${canExpenseCreate ? '<button class="btn btn-outline btn-sm" id="epo-new-btn">+ Expense PO</button>' : ''}
      ${canEdit ? '<button class="btn btn-outline btn-sm" id="po-manual-btn">+ Manual PO</button><button class="btn btn-primary btn-sm" id="po-auto-btn">Auto-Generate POs</button>' : ''}`;

    const tabsHtml = `
      <div class="tabs">
        ${canViewInvPo ? `
          <button class="tab-btn ${state.purchasingTab === 'low-stock' ? 'active' : ''}" data-ptab="low-stock">Low-Stock Replenishment</button>
          <button class="tab-btn ${state.purchasingTab === 'active' ? 'active' : ''}" data-ptab="active">Active POs</button>
          <button class="tab-btn ${state.purchasingTab === 'all' ? 'active' : ''}" data-ptab="all">All POs</button>` : ''}
        <button class="tab-btn ${state.purchasingTab === 'expense' ? 'active' : ''}" data-ptab="expense">Expense / Supplies POs</button>
      </div>`;

    if (state.purchasingTab === 'low-stock') {
      const items = await api('/api/purchasing/low-stock');
      $('#view-content').innerHTML = `${tabsHtml}
        <div class="card"><div class="table-wrap"><table>
          <thead><tr><th>${tip('SKU', 'Unique catalog Stock Keeping Unit identifier.')}</th><th>${tip('Preferred Vendor', 'Active supplier that Auto-PO replenishment routes to (uses alternate vendor contract if marked Preferred).')}</th><th>Product</th><th class="text-right">${tip('Pos / ROP', 'Inventory Position (On-Hand − Allocated + Incoming POs) vs. Reorder Point minimum threshold. Flagged when Position drops below ROP.')}</th><th class="text-right">${tip('Suggest', 'Recommended order quantity to replenish stock up to 2× the Reorder Point buffer.')}</th><th>${tip('Urgency', 'BACKORDERED = net stock below 0; OUT OF STOCK = 0 on hand; LOW STOCK = below ROP.')}</th><th>Actions</th></tr></thead>
          <tbody>${items.length ? items.slice(0, 120).map((i) => `
            <tr>
              <td>#${i.product_id}</td>
              <td>${esc(i.brand_name)}${i.using_alternate_vendor ? ' <span class="badge badge-indigo">Alt</span>' : ''}${i.alternate_vendor_count > 0 ? `<div class="sm muted">${i.alternate_vendor_count} alt supplier(s)</div>` : ''}</td>
              <td>${esc(i.product_name)} (${esc(i.sub_type)})</td>
              <td class="text-right">${i.inventory_position} / ${i.reorder_point}</td>
              <td class="text-right"><strong>${i.suggested_order_qty}</strong></td>
              <td>${statusBadge(i.urgency)}</td>
              <td class="flex">
                <button class="btn btn-outline btn-sm" data-lpv="${i.product_id}">Vendors</button>
                ${canEdit ? `<button class="btn btn-outline btn-sm" data-rop="${i.product_id}" data-cur="${i.reorder_point}">ROP</button>` : ''}
              </td>
            </tr>`).join('')
            : '<tr><td colspan="7" class="muted">All SKUs are above their reorder points.</td></tr>'}</tbody>
        </table></div></div>`;
      $('#view-content').querySelectorAll('[data-lpv]').forEach((b) => {
        const i = items.find((x) => x.product_id == b.dataset.lpv);
        b.onclick = () => openProductVendorsModal(i.product_id, `${i.product_name} (${i.sub_type})`, renderPurchasing);
      });
      if (canEdit) {
        $('#view-content').querySelectorAll('[data-rop]').forEach((b) => {
          b.onclick = () => {
            openModal(`Update Reorder Point — #${b.dataset.rop}`, `
              <form id="rop-form">
                <div class="form-group"><label>New Reorder Point (>= 0)</label><input name="rop" type="number" min="0" value="${b.dataset.cur}" required /></div>
                <button class="btn btn-primary" type="submit">Save Threshold</button>
              </form>`);
            $('#rop-form').onsubmit = async (e) => {
              e.preventDefault();
              try {
                await api(`/api/purchasing/reorder-point/${b.dataset.rop}`, { method: 'PATCH', body: JSON.stringify({ reorder_point: Number(new FormData(e.target).get('rop')) }) });
                closeModal(); toast('Reorder point updated.'); renderPurchasing();
              } catch (err) { toast(err.message, 'error'); }
            };
          };
        });
      }
    } else if (state.purchasingTab === 'expense') {
      const data = await api('/api/purchasing/expense-pos');
      const s = data.summary || {};
      const rows = data.items || [];
      $('#view-content').innerHTML = `${tabsHtml}
        <div class="kpi-grid">
          <div class="kpi-card"><div class="kpi-label">Pending Approval</div><div class="kpi-value">${num(s.pending_approval_count)}</div><div class="kpi-sub">${num(s.approved_count)} approved awaiting delivery</div></div>
          <div class="kpi-card"><div class="kpi-label">Open AP Balance</div><div class="kpi-value">${money(s.open_ap_balance)}</div><div class="kpi-sub">${num(s.open_ap_count)} received unpaid invoice(s)</div></div>
          <div class="kpi-card"><div class="kpi-label">Paid AP Total</div><div class="kpi-value">${money(s.paid_total)}</div><div class="kpi-sub">Settled non-inventory spend</div></div>
          <div class="kpi-card"><div class="kpi-label">Total Supplies Spend</div><div class="kpi-value">${money(s.total_spend)}</div><div class="kpi-sub">Excludes rejected &amp; cancelled</div></div>
        </div>
        <div class="card">
          <div class="filter-bar">
            <input id="epo-search" type="search" placeholder="Search EPO #, vendor, department..." />
            <select id="epo-st-filter">
              <option value="ALL">All Statuses</option>
              <option value="PENDING_APPROVAL">Pending Approval</option>
              <option value="APPROVED">Approved</option>
              <option value="RECEIVED">Received</option>
              <option value="REJECTED">Rejected</option>
              <option value="CANCELLED">Cancelled</option>
            </select>
            <select id="epo-ap-filter">
              <option value="ALL">All AP States</option>
              <option value="UNBILLED">Unbilled</option>
              <option value="OPEN_AP">Open AP</option>
              <option value="PAID">Paid</option>
            </select>
          </div>
          <div class="table-wrap"><table id="epo-table">
            <thead><tr><th>${tip('EPO #', 'Non-Inventory / Expense Purchase Order number (9001+). Never affects sellable inventory or bin capacity.')}</th><th>Vendor</th><th>${tip('Dept', 'Department requesting the supplies or expense item.')}</th><th>Status</th><th>${tip('AP', 'Accounts Payable state: UNBILLED (not received), OPEN_AP (received & unpaid), PAID (settled).')}</th><th>${tip('ETA', 'Expected delivery date (YYYY-MM-DD).')}</th><th class="text-right">Total</th><th>Actions</th></tr></thead>
            <tbody></tbody>
          </table></div>
        </div>`;

      const paintEpos = () => {
        const q = $('#epo-search').value.trim().toLowerCase();
        const st = $('#epo-st-filter').value;
        const ap = $('#epo-ap-filter').value;
        const filtered = rows.filter((e) => {
          const matchQ = !q || `${e.epo_number} ${e.vendor_name} ${e.department} ${e.notes || ''}`.toLowerCase().includes(q);
          return matchQ && (st === 'ALL' || e.status === st) && (ap === 'ALL' || e.ap_status === ap);
        });
        $('#epo-table tbody').innerHTML = filtered.length ? filtered.map((e) => `
          <tr>
            <td><button type="button" class="btn btn-outline btn-sm" data-epodet="${e.epo_number}">#${e.epo_number}</button></td>
            <td><strong>${esc(e.vendor_name)}</strong><div class="sm muted">${e.line_count} line(s)</div></td>
            <td>${esc(e.department)}</td>
            <td>${statusBadge(e.status)}</td>
            <td>${statusBadge(e.ap_status)}</td>
            <td>${esc(e.expected_delivery_date)}</td>
            <td class="text-right"><strong>${money(e.total_cost)}</strong></td>
            <td class="flex wrap">
              ${e.status === 'PENDING_APPROVAL' && canExpenseApprove ? `
                <button class="btn btn-success btn-sm" data-epoact="approve" data-epo="${e.epo_number}">Approve</button>
                <button class="btn btn-danger btn-sm" data-epoact="reject" data-epo="${e.epo_number}">Reject</button>` : ''}
              ${e.status === 'APPROVED' && canExpenseCreate ? `<button class="btn btn-success btn-sm" data-eporec="${e.epo_number}">Receive</button>` : ''}
              ${e.status === 'RECEIVED' && e.ap_status === 'OPEN_AP' && canExpensePay ? `<button class="btn btn-primary btn-sm" data-epopay="${e.epo_number}">Pay AP</button>` : ''}
              ${['PENDING_APPROVAL', 'APPROVED'].includes(e.status) && (canExpenseCreate || canExpenseApprove) ? `<button class="btn btn-outline btn-sm" data-epocan="${e.epo_number}">Cancel</button>` : ''}
            </td>
          </tr>`).join('') : '<tr><td colspan="8" class="muted">No expense purchase orders match your filters.</td></tr>';

        $('#epo-table').querySelectorAll('[data-epodet]').forEach((b) => {
          b.onclick = async () => {
            const det = await api(`/api/purchasing/expense-pos/${b.dataset.epodet}`);
            const h = det.header;
            openModal(`Expense PO #${h.epo_number} — ${h.vendor_name}`, `
              <div class="flex wrap mb-2">${statusBadge(h.status)} ${statusBadge(h.ap_status)} <span class="sm muted">${esc(h.department)} · ETA ${esc(h.expected_delivery_date)}</span></div>
              ${h.notes ? `<div class="alert alert-info">${esc(h.notes)}</div>` : ''}
              <div class="table-wrap"><table>
                <thead><tr><th>Category</th><th>Description</th><th class="text-right">Qty</th><th class="text-right">Unit Cost</th><th class="text-right">Total</th></tr></thead>
                <tbody>${det.lines.map((l) => `<tr><td>${esc(l.expense_category)}</td><td>${esc(l.description)}</td><td class="text-right">${l.quantity} ${esc(l.unit)}</td><td class="text-right">${money(l.unit_cost)}</td><td class="text-right">${money(l.line_total)}</td></tr>`).join('')}</tbody>
              </table></div>
              <div class="text-right mt-2">
                <div class="sm muted">Subtotal: ${money(h.subtotal)} · Shipping/Tax: ${money(h.shipping_tax_cost)}</div>
                <div style="font-size:16px;font-weight:700;">Total: ${money(h.total_cost)}</div>
                <div class="sm muted mt-1">Created by ${esc(h.created_by || 'system')}${h.approved_by ? ` · Reviewed by ${esc(h.approved_by)}` : ''}${h.paid_date ? ` · Paid ${esc(h.paid_date)}` : ''}</div>
              </div>`);
          };
        });
        $('#epo-table').querySelectorAll('[data-epoact]').forEach((b) => {
          b.onclick = async () => {
            try {
              const res = await api(`/api/purchasing/expense-pos/${b.dataset.epo}/review`, { method: 'POST', body: JSON.stringify({ decision: b.dataset.epoact }) });
              toast(res.message); renderPurchasing();
            } catch (err) { toast(err.message, 'error'); }
          };
        });
        $('#epo-table').querySelectorAll('[data-eporec]').forEach((b) => {
          b.onclick = () => {
            openModal(`Receive Expense PO #${b.dataset.eporec}`, `
              <form id="epo-rec-form">
                <div class="form-group"><label>Shipping / Tax Charge ($)</label><input name="shipping_tax_cost" type="number" step="0.01" min="0" value="0" /></div>
                <div class="sm muted mb-2">Non-inventory supplies will not change sellable stock or bin capacity; this posts directly to OPEN_AP.</div>
                <button type="submit" class="btn btn-success">Mark Received &amp; Post AP</button>
              </form>`);
            $('#epo-rec-form').onsubmit = async (e) => {
              e.preventDefault();
              const ship = Number(new FormData(e.target).get('shipping_tax_cost') || 0);
              try {
                const res = await api(`/api/purchasing/expense-pos/${b.dataset.eporec}/receive`, { method: 'POST', body: JSON.stringify({ shipping_tax_cost: ship }) });
                closeModal(); toast(res.message); renderPurchasing();
              } catch (err) { toast(err.message, 'error'); }
            };
          };
        });
        $('#epo-table').querySelectorAll('[data-epopay]').forEach((b) => {
          b.onclick = async () => {
            try {
              const res = await api(`/api/purchasing/expense-pos/${b.dataset.epopay}/pay`, { method: 'POST' });
              toast(res.message); renderPurchasing();
            } catch (err) { toast(err.message, 'error'); }
          };
        });
        $('#epo-table').querySelectorAll('[data-epocan]').forEach((b) => {
          b.onclick = async () => {
            if (!confirm(`Cancel Expense PO #${b.dataset.epocan}?`)) return;
            try {
              const res = await api(`/api/purchasing/expense-pos/${b.dataset.epocan}/cancel`, { method: 'POST' });
              toast(res.message); renderPurchasing();
            } catch (err) { toast(err.message, 'error'); }
          };
        });
      };
      paintEpos();
      $('#epo-search').oninput = paintEpos;
      $('#epo-st-filter').onchange = paintEpos;
      $('#epo-ap-filter').onchange = paintEpos;
    } else {
      const filter = state.purchasingTab === 'active' ? 'ACTIVE' : 'ALL';
      const pos = await api(`/api/purchasing/pos?status_filter=${filter}`);
      $('#view-content').innerHTML = `${tabsHtml}
        <div class="card"><div class="table-wrap"><table>
          <thead><tr><th>PO #</th><th>Brand</th><th>Status</th><th>${tip('ETA', 'Expected dock delivery date (YYYY-MM-DD).')}</th><th class="text-right">${tip('Rec / Ord', 'Units received at the dock vs. total units ordered on this PO.')}</th><th class="text-right">${tip('Merch Total', 'Wholesale merchandise subtotal before outside carrier freight charges.')}</th>${canEdit ? '<th>Actions</th>' : ''}</tr></thead>
          <tbody>${pos.length ? pos.map((p) => `
            <tr><td><strong>#${p.po_number}</strong></td><td>${esc(p.brand_name)}</td><td>${statusBadge(p.status)}</td><td>${esc(p.expected_delivery_date)}</td>
            <td class="text-right">${p.total_received}/${p.total_ordered}</td><td class="text-right">${money(p.merchandise_total)}</td>
            ${canEdit ? `<td class="flex">
              ${['OPEN', 'PARTIAL'].includes(p.status) ? `<button class="btn btn-success btn-sm" data-recpo="${p.po_number}">Receive</button>` : ''}
              ${p.status === 'OPEN' ? `<button class="btn btn-danger btn-sm" data-canpo="${p.po_number}">Cancel</button>` : ''}
            </td>` : ''}</tr>`).join('') : '<tr><td colspan="7" class="muted">No purchase orders found.</td></tr>'}</tbody>
        </table></div></div>`;
      if (canEdit) {
        $('#view-content').querySelectorAll('[data-recpo]').forEach((b) => {
          b.onclick = async () => {
            const detail = await api(`/api/purchasing/pos/${b.dataset.recpo}`);
            const openLines = detail.lines.filter((l) => l.quantity_ordered > l.quantity_received);
            openModal(`Receive PO #${b.dataset.recpo} — ${detail.header.brand_name}`, `
              <form id="rec-po-form">
                ${openLines.map((l) => `
                  <div class="form-row mb-1">
                    <div><strong>#${l.product_id} ${esc(l.product_name)}</strong><div class="sm muted">Remaining: ${l.quantity_ordered - l.quantity_received}</div></div>
                    <input type="number" min="0" value="${l.quantity_ordered - l.quantity_received}" data-pid="${l.product_id}" style="max-width:120px;" />
                  </div>`).join('')}
                <div class="form-group mt-1"><label>Outside Carrier Freight Bill ($)</label><input id="rec-freight" type="number" step="0.01" min="0" value="0" /></div>
                <button class="btn btn-success" type="submit">Post Dock Receipt</button>
              </form>`);
            $('#rec-po-form').onsubmit = async (e) => {
              e.preventDefault();
              const lines = [...$('#rec-po-form').querySelectorAll('[data-pid]')].map((el) => ({ product_id: Number(el.dataset.pid), quantity: Number(el.value || 0) }));
              try {
                const res = await api(`/api/purchasing/pos/${b.dataset.recpo}/receive`, { method: 'POST', body: JSON.stringify({ lines, freight_bill: Number($('#rec-freight').value || 0) }) });
                closeModal(); toast(res.message); renderPurchasing();
              } catch (err) { toast(err.message, 'error'); }
            };
          };
        });
        $('#view-content').querySelectorAll('[data-canpo]').forEach((b) => {
          b.onclick = async () => {
            if (!confirm(`Cancel PO #${b.dataset.canpo}?`)) return;
            try { await api(`/api/purchasing/pos/${b.dataset.canpo}/cancel`, { method: 'POST' }); toast('PO cancelled.'); renderPurchasing(); }
            catch (err) { toast(err.message, 'error'); }
          };
        });
      }
    }

    $('#view-content').querySelectorAll('[data-ptab]').forEach((b) => {
      b.onclick = () => { state.purchasingTab = b.dataset.ptab; renderPurchasing(); };
    });
    if (canExpenseCreate && $('#epo-new-btn')) {
      $('#epo-new-btn').onclick = async () => {
        const meta = await api('/api/purchasing/expense-pos');
        const defaultEta = new Date(Date.now() + 7 * 86400000).toISOString().slice(0, 10);
        const draftLines = [];
        openModal('Submit Non-Inventory / Expense PO', `
          <div class="form-row">
            <div class="form-group"><label>Vendor Name</label><input id="epo-vendor" placeholder="e.g. Uline Packaging Supply" required /></div>
            <div class="form-group"><label>Department</label><select id="epo-dept">${meta.departments.map((d) => `<option>${esc(d)}</option>`).join('')}</select></div>
            <div class="form-group"><label>Expected Date</label><input id="epo-eta" type="date" value="${defaultEta}" /></div>
          </div>
          <div class="form-group"><label>Notes (optional)</label><input id="epo-notes" placeholder="Reason or budget code" /></div>
          <div class="form-row mb-1">
            <div class="form-group"><label>Category</label><select id="epo-cat">${meta.categories.map((c) => `<option>${esc(c)}</option>`).join('')}</select></div>
            <div class="form-group"><label>Description</label><input id="epo-desc" placeholder="e.g. Stretch wrap rolls" /></div>
            <div class="form-group" style="max-width:90px;"><label>Qty</label><input id="epo-qty" type="number" step="0.01" min="0.01" value="1" /></div>
            <div class="form-group" style="max-width:100px;"><label>Unit</label><input id="epo-unit" value="EA" /></div>
            <div class="form-group" style="max-width:110px;"><label>Unit Cost</label><input id="epo-cost" type="number" step="0.01" min="0" value="0" /></div>
          </div>
          <button type="button" class="btn btn-outline btn-sm mb-2" id="epo-addline">+ Add Expense Line</button>
          <div id="epo-lines" class="table-wrap mb-2"></div>
          <div class="flex-between wrap">
            <div>
              <strong id="epo-total">Subtotal: $0.00</strong>
              ${canExpenseApprove ? '<label class="flex sm mt-1"><input type="checkbox" id="epo-auto-app" /> Approve immediately</label>' : ''}
            </div>
            <button type="button" class="btn btn-primary" id="epo-submit">Submit Expense PO</button>
          </div>`);
        const renderDraft = () => {
          const sum = draftLines.reduce((a, l) => a + l.quantity * l.unit_cost, 0);
          $('#epo-total').textContent = `Subtotal: ${money(sum)}`;
          $('#epo-lines').innerHTML = draftLines.length ? `<table><thead><tr><th>Category</th><th>Description</th><th class="text-right">Qty</th><th class="text-right">Cost</th><th></th></tr></thead>
            <tbody>${draftLines.map((l, i) => `<tr><td>${esc(l.expense_category)}</td><td>${esc(l.description)}</td><td class="text-right">${l.quantity} ${esc(l.unit)}</td><td class="text-right">${money(l.unit_cost)}</td><td><button type="button" class="btn btn-outline btn-sm" data-erm="${i}">&times;</button></td></tr>`).join('')}</tbody></table>`
            : '<div class="muted sm">No expense lines added yet.</div>';
          $('#epo-lines').querySelectorAll('[data-erm]').forEach((b) => { b.onclick = () => { draftLines.splice(Number(b.dataset.erm), 1); renderDraft(); }; });
        };
        $('#epo-addline').onclick = () => {
          const desc = $('#epo-desc').value.trim();
          if (!desc) return toast('Enter an item description.', 'error');
          draftLines.push({
            expense_category: $('#epo-cat').value,
            description: desc,
            unit: $('#epo-unit').value.trim() || 'EA',
            quantity: Number($('#epo-qty').value || 1),
            unit_cost: Number($('#epo-cost').value || 0),
          });
          $('#epo-desc').value = '';
          renderDraft();
        };
        $('#epo-submit').onclick = async () => {
          const vendor = $('#epo-vendor').value.trim();
          if (!vendor) return toast('Enter a vendor name.', 'error');
          if (!draftLines.length) return toast('Add at least one expense line.', 'error');
          try {
            const res = await api('/api/purchasing/expense-pos', {
              method: 'POST',
              body: JSON.stringify({
                vendor_name: vendor,
                department: $('#epo-dept').value,
                expected_delivery_date: $('#epo-eta').value,
                notes: $('#epo-notes').value.trim() || null,
                auto_approve: Boolean($('#epo-auto-app')?.checked),
                items: draftLines,
              }),
            });
            closeModal(); toast(res.message); state.purchasingTab = 'expense'; renderPurchasing();
          } catch (err) { toast(err.message, 'error'); }
        };
        renderDraft();
      };
    }
    if (canEdit && $('#po-auto-btn')) {
      $('#po-auto-btn').onclick = async () => {
        try {
          const res = await api('/api/purchasing/auto-replenish', { method: 'POST', body: JSON.stringify({ lead_days: 14 }) });
          toast(res.message); state.purchasingTab = 'active'; renderPurchasing();
        } catch (e) { toast(e.message, 'error'); }
      };
    }
    if (canEdit && $('#po-manual-btn')) {
      $('#po-manual-btn').onclick = async () => {
        const hier = await api('/api/catalog/hierarchy');
        const defaultEta = new Date(Date.now() + 14 * 86400000).toISOString().slice(0, 10);
        const draftLines = [];
        openModal('Create Manual Purchase Order', `
          <div class="form-row">
            <div class="form-group"><label>Vendor Brand</label><select id="mpo-brand">${hier.brands.map((b) => `<option value="${b.brand_id}">${esc(b.brand_name)}</option>`).join('')}</select></div>
            <div class="form-group"><label>Expected Delivery Date</label><input id="mpo-eta" type="date" value="${defaultEta}" /></div>
          </div>
          <div class="form-row mb-1">
            <div class="form-group"><label>Orderable SKU (Primary + Approved Alternates)</label><select id="mpo-sku"></select></div>
            <div class="form-group" style="max-width:100px;"><label>Qty</label><input id="mpo-qty" type="number" min="1" value="25" /></div>
            <div class="form-group" style="max-width:120px;"><label>Unit Cost ($)</label><input id="mpo-cost" type="number" step="0.01" min="0" value="0" /></div>
          </div>
          <button type="button" class="btn btn-outline btn-sm mb-2" id="mpo-addline">+ Add Line</button>
          <div id="mpo-lines" class="table-wrap mb-2"></div>
          <div class="flex-between">
            <strong id="mpo-total">Subtotal: $0.00</strong>
            <button type="button" class="btn btn-primary" id="mpo-submit">Submit Manual PO</button>
          </div>`);

        const refreshBrandSkus = async () => {
          const bid = Number($('#mpo-brand').value);
          const matching = await api(`/api/purchasing/vendors/${bid}/products`);
          $('#mpo-sku').innerHTML = matching.map((p) => {
            const tag = p.relationship === 'Approved Alternate' ? ' [Alt Supplier]' : '';
            return `<option value="${p.product_id}" data-cost="${p.effective_cost}">#${p.product_id} ${esc(p.product_name)} (${esc(p.sub_type)})${tag} · ${p.lead_time_days}d</option>`;
          }).join('');
          if (matching.length) $('#mpo-cost').value = matching[0].effective_cost;
        };
        const renderDraft = () => {
          const sum = draftLines.reduce((a, l) => a + l.quantity_ordered * l.unit_cost, 0);
          $('#mpo-total').textContent = `Subtotal: ${money(sum)}`;
          $('#mpo-lines').innerHTML = draftLines.length ? `<table><thead><tr><th>SKU</th><th class="text-right">Qty</th><th class="text-right">Cost</th><th></th></tr></thead>
            <tbody>${draftLines.map((l, i) => `<tr><td>#${l.product_id} ${esc(l.label)}</td><td class="text-right">${l.quantity_ordered}</td><td class="text-right">${money(l.unit_cost)}</td><td><button class="btn btn-outline btn-sm" data-mrm="${i}">&times;</button></td></tr>`).join('')}</tbody></table>`
            : '<div class="muted sm">No lines added yet.</div>';
          $('#mpo-lines').querySelectorAll('[data-mrm]').forEach((b) => { b.onclick = () => { draftLines.splice(Number(b.dataset.mrm), 1); renderDraft(); }; });
        };
        $('#mpo-brand').onchange = async () => { draftLines.length = 0; await refreshBrandSkus(); renderDraft(); };
        $('#mpo-sku').onchange = () => { $('#mpo-cost').value = $('#mpo-sku').selectedOptions[0]?.dataset.cost || 0; };
        $('#mpo-addline').onclick = () => {
          const sel = $('#mpo-sku');
          if (!sel.value) return;
          draftLines.push({ product_id: Number(sel.value), label: sel.selectedOptions[0].textContent, quantity_ordered: Number($('#mpo-qty').value || 1), unit_cost: Number($('#mpo-cost').value || 0) });
          renderDraft();
        };
        $('#mpo-submit').onclick = async () => {
          if (!draftLines.length) return toast('Add at least one line item.', 'error');
          try {
            const res = await api('/api/purchasing/pos', { method: 'POST', body: JSON.stringify({ brand_id: Number($('#mpo-brand').value), expected_delivery_date: $('#mpo-eta').value, items: draftLines.map(({ product_id, quantity_ordered, unit_cost }) => ({ product_id, quantity_ordered, unit_cost })) }) });
            closeModal(); toast(res.message); state.purchasingTab = 'active'; renderPurchasing();
          } catch (err) { toast(err.message, 'error'); }
        };
        await refreshBrandSkus();
        renderDraft();
      };
    }
  }

  // --- 7. WAREHOUSE BINS ---
  async function renderWarehouse() {
    const canEdit = hasPerm('WAREHOUSE_MANAGE');
    const canKpi = hasPerm('WAREHOUSE_KPI');
    $('#topbar-actions').innerHTML = canEdit ? `
      <button class="btn btn-outline btn-sm" id="wh-putaway-btn">+ Putaway SKU</button>
      <button class="btn btn-primary btn-sm" id="wh-add-bin">+ New Bin</button>` : '';

    const cap = canKpi ? await api(`/api/warehouse/capacity?horizon=${state.warehouseHorizon}`) : null;
    const capColor = (pct) => pct > 100 ? 'var(--rose)' : (pct >= 85 ? 'var(--amber)' : 'var(--emerald)');
    const horizonTabs = [['day', 'Next Day'], ['week', 'Next Week'], ['month', 'Next Month'], ['all', 'All Incoming']];
    const capHtml = cap ? `
      <div class="card">
        <div class="card-header">
          <h3 class="card-title">Warehouse Capacity &amp; Post-Receiving PO Projection</h3>
          <span class="sm muted">${cap.active_po_count} PO(s) due${cap.cutoff_date ? ` by ${esc(cap.cutoff_date)}` : ''} (+${num(cap.incoming_units)} units / +${cap.incoming_pallets} pallets)</span>
        </div>
        <div class="period-bar">
          ${horizonTabs.map(([k, lbl]) => `<button type="button" class="period-btn ${state.warehouseHorizon === k ? 'active' : ''}" data-whhz="${k}">${lbl}</button>`).join('')}
        </div>
        ${(cap.over_bin_capacity || cap.over_pallet_capacity) ? `
          <div class="alert alert-danger">
            <strong>CAPACITY WARNING:</strong> Receiving incoming POs in this window projects the warehouse <strong>PAST 100% CAPACITY</strong>
            (Bins: ${cap.projected_bin_occupancy_pct}% / +${cap.overflow_bins} overflow bins &middot; Pallets: ${cap.projected_pallet_pct}% / +${cap.overflow_pallets} overflow pallets).
          </div>` : ''}
        <div class="cap-grid">
          <div class="cap-meter">
            <div class="flex-between"><strong>${tip('Current Bin Occupancy', 'Percentage of warehouse rack bins that currently have at least one SKU assigned.')}</strong><strong>${cap.bin_occupancy_pct}%</strong></div>
            <div class="cap-bar"><div class="cap-fill" style="width:${Math.min(100, cap.bin_occupancy_pct)}%;background:${capColor(cap.bin_occupancy_pct)};"></div></div>
            <div class="sm muted">${cap.occupied_bins} of ${cap.total_bins} bins occupied &middot; ${cap.empty_bins} empty (${cap.empty_pick_bins} Pick / ${cap.empty_storage_bins} Storage)</div>
          </div>
          <div class="cap-meter">
            <div class="flex-between"><strong>${tip('Projected Bins (After POs)', 'Estimated bin utilization once open POs due in the selected window arrive (may exceed 100% to warn of overflow).')}</strong><strong style="color:${capColor(cap.projected_bin_occupancy_pct)};">${cap.projected_bin_occupancy_pct}%</strong></div>
            <div class="cap-bar"><div class="cap-fill" style="width:${Math.min(100, cap.projected_bin_occupancy_pct)}%;background:${capColor(cap.projected_bin_occupancy_pct)};"></div></div>
            <div class="sm muted">${cap.projected_occupied_bins} / ${cap.total_bins} bins (+${cap.additional_bins_needed} needed for incoming)</div>
          </div>
          <div class="cap-meter">
            <div class="flex-between"><strong>Current Pallet Load</strong><strong>${cap.current_pallet_pct}%</strong></div>
            <div class="cap-bar"><div class="cap-fill" style="width:${Math.min(100, cap.current_pallet_pct)}%;background:${capColor(cap.current_pallet_pct)};"></div></div>
            <div class="sm muted">${cap.current_pallets_used} / ${cap.total_pallet_capacity} pallet positions</div>
          </div>
          <div class="cap-meter">
            <div class="flex-between"><strong>Projected Pallets (After POs)</strong><strong style="color:${capColor(cap.projected_pallet_pct)};">${cap.projected_pallet_pct}%</strong></div>
            <div class="cap-bar"><div class="cap-fill" style="width:${Math.min(100, cap.projected_pallet_pct)}%;background:${capColor(cap.projected_pallet_pct)};"></div></div>
            <div class="sm muted">${cap.projected_pallets} / ${cap.total_pallet_capacity} pallet positions</div>
          </div>
        </div>
      </div>` : '';

    $('#view-content').innerHTML = `${capHtml}
      <div class="tabs">
        ${[['all','All Bins'],['occupied','Occupied'],['empty_pick','Empty Pick'],['empty_storage','Empty Storage']].map(([k, lbl]) => `
          <button class="tab-btn ${state.warehouseFilter === k ? 'active' : ''}" data-wf="${k}">${lbl}</button>`).join('')}
      </div>
      <div class="card">
        <div class="filter-bar">
          <input id="wh-search" type="search" placeholder="Search product #, description, or bin barcode..." style="max-width:380px;" />
          <span id="wh-count" class="muted sm"></span>
        </div>
        <div class="table-wrap"><table id="wh-table">
          <thead><tr><th>Barcode</th><th>Type</th><th>Zone</th><th class="text-right">${tip('Pallets', 'Maximum number of full pallets this rack slot can hold.')}</th><th>Details</th>${canEdit ? '<th></th>' : ''}</tr></thead>
          <tbody></tbody>
        </table></div>
      </div>`;

    const loadBins = async (q = '') => {
      const qs = new URLSearchParams({ filter_mode: state.warehouseFilter });
      if (q.trim()) qs.set('search', q.trim());
      const rows = await api(`/api/warehouse/locations?${qs.toString()}`);
      $('#wh-count').textContent = `Showing ${Math.min(rows.length, 100)} of ${rows.length} result(s)`;
      $('#wh-table tbody').innerHTML = rows.length ? rows.slice(0, 100).map((r) => `
        <tr>
          <td><code>${esc(r.barcode)}</code></td>
          <td>${esc(r.location_type)}</td>
          <td>${esc(r.room)}</td>
          <td class="text-right">${r.pallet_capacity}</td>
          <td>${r.product_name ? `#${r.product_id} ${esc(r.product_name)} (${r.is_primary_pick ? 'PRIMARY' : 'OVERSTOCK'}, max ${r.max_unit_capacity})` : esc(r.assigned_summary || `${r.assigned_count || 0} item(s)`)}</td>
          ${canEdit ? `<td class="flex">
            ${r.product_id ? `<button class="btn btn-outline btn-sm" data-unslot="${r.product_id}||${esc(r.barcode)}">Remove</button>` : ''}
            <button class="btn btn-danger btn-sm" data-delbin="${esc(r.barcode)}">&times;</button>
          </td>` : ''}
        </tr>`).join('') : '<tr><td colspan="6" class="muted">No matching bins found.</td></tr>';
      if (canEdit) {
        $('#wh-table').querySelectorAll('[data-unslot]').forEach((b) => {
          b.onclick = async () => {
            const [product_id, barcode] = b.dataset.unslot.split('||');
            try { await api('/api/warehouse/putaway', { method: 'DELETE', body: JSON.stringify({ product_id: Number(product_id), barcode }) }); toast('Product unassigned from bin.'); renderWarehouse(); }
            catch (err) { toast(err.message, 'error'); }
          };
        });
        $('#wh-table').querySelectorAll('[data-delbin]').forEach((b) => {
          b.onclick = async () => {
            if (!confirm(`Delete bin ${b.dataset.delbin}?`)) return;
            try { await api(`/api/warehouse/locations/${encodeURIComponent(b.dataset.delbin)}`, { method: 'DELETE' }); toast('Bin deleted.'); renderWarehouse(); }
            catch (err) { toast(err.message, 'error'); }
          };
        });
      }
    };
    await loadBins();
    let timer = null;
    $('#wh-search').oninput = (e) => { clearTimeout(timer); timer = setTimeout(() => loadBins(e.target.value), 180); };
    $('#view-content').querySelectorAll('[data-wf]').forEach((b) => {
      b.onclick = () => { state.warehouseFilter = b.dataset.wf; renderWarehouse(); };
    });
    $('#view-content').querySelectorAll('[data-whhz]').forEach((b) => {
      b.onclick = () => { state.warehouseHorizon = b.dataset.whhz; renderWarehouse(); };
    });

    if (canEdit) {
      $('#wh-putaway-btn').onclick = () => {
        openModal('Assign Product to Bin (Putaway)', `
          <form id="put-form">
            <div class="form-group"><label>Product ID</label><input name="product_id" type="number" required /></div>
            <div class="form-group"><label>Bin Barcode</label><input name="barcode" placeholder="MAIN-FL1-DRY-A-1-L1" required /></div>
            <div class="form-group flex"><input name="is_primary_pick" type="checkbox" checked /> <label style="margin:0;">Primary Pick Bin</label></div>
            <button class="btn btn-primary" type="submit">Assign Putaway</button>
          </form>`);
        $('#put-form').onsubmit = async (e) => {
          e.preventDefault();
          const fd = new FormData(e.target);
          try {
            const res = await api('/api/warehouse/putaway', { method: 'POST', body: JSON.stringify({ product_id: Number(fd.get('product_id')), barcode: fd.get('barcode'), is_primary_pick: fd.get('is_primary_pick') === 'on' }) });
            closeModal(); toast(res.message); renderWarehouse();
          } catch (err) { toast(err.message, 'error'); }
        };
      };
      $('#wh-add-bin').onclick = () => {
        openModal('Create Bin Location', `
          <form id="bin-form">
            <div class="form-row">
              <div class="form-group"><label>Building</label><input name="building" value="MAIN" required /></div>
              <div class="form-group"><label>Floor</label><input name="floor" value="FL1" required /></div>
              <div class="form-group"><label>Room/Zone</label><input name="room" value="DRY" required /></div>
            </div>
            <div class="form-row">
              <div class="form-group"><label>Aisle</label><input name="aisle" required /></div>
              <div class="form-group"><label>Rack</label><input name="rack" required /></div>
              <div class="form-group"><label>Level</label><input name="level" value="L1" required /></div>
            </div>
            <div class="form-row">
              <div class="form-group"><label>Type</label><select name="location_type"><option>Pick</option><option>Storage</option></select></div>
              <div class="form-group"><label>Pallet Capacity</label><input name="pallet_capacity" type="number" min="1" value="2" required /></div>
            </div>
            <button class="btn btn-primary" type="submit">Create Bin</button>
          </form>`);
        $('#bin-form').onsubmit = async (e) => {
          e.preventDefault();
          const fd = new FormData(e.target);
          try {
            const res = await api('/api/warehouse/locations', { method: 'POST', body: JSON.stringify(Object.assign(Object.fromEntries(fd.entries()), { pallet_capacity: Number(fd.get('pallet_capacity')) })) });
            closeModal(); toast(res.message); renderWarehouse();
          } catch (err) { toast(err.message, 'error'); }
        };
      };
    }
  }

  // --- 8. AUDITING ---
  async function renderAuditing() {
    const canAudit = hasPerm('AUDITING');
    const canKpi = hasPerm('AUDITING_KPI');
    const canChangeLog = hasPerm('CHANGE_LOG_VIEW');
    if (!canAudit && canChangeLog) {
      state.auditTab = 'changelog';
    } else if (!['books', 'ledger', 'changelog'].includes(state.auditTab) || (state.auditTab === 'changelog' && !canChangeLog)) {
      state.auditTab = canAudit ? 'books' : 'changelog';
    }
    $('#topbar-actions').innerHTML = canAudit ? `<button class="btn btn-primary btn-sm" id="au-new-book">+ Generate Book</button>` : '';
    const summary = canKpi ? await api(`/api/auditing/summary?period=${state.auditPeriod}`) : null;
    const summaryHtml = summary ? `
      ${renderPeriodBar(state.auditPeriod, 'data-aper', summary.date_range)}
      <div class="kpi-grid">
        <div class="kpi-card"><div class="kpi-label">Cycle Count Books</div><div class="kpi-value">${summary.total_books}</div><div class="kpi-sub">Open: <strong>${summary.open_books}</strong> &middot; Completed: <strong>${summary.completed_books}</strong>${summary.cancelled_books ? ` &middot; Cancelled: ${summary.cancelled_books}` : ''}</div></div>
        <div class="kpi-card"><div class="kpi-label">Accuracy</div><div class="kpi-value">${summary.accuracy_pct.toFixed(1)}%</div><div class="kpi-sub">${summary.exact_matches}/${summary.total_counted} exact ${summary.yoy_comparison ? yoyChip(summary.yoy_comparison.accuracy_delta_pts, ' pts') : ''}</div></div>
        <div class="kpi-card"><div class="kpi-label">${tip('Net Variance', 'Surplus dollar value minus shrinkage dollar value across counted SKUs at landed cost.')}</div><div class="kpi-value">${signedMoney(summary.net_variance_dollars)}</div><div class="kpi-sub">Surplus +${summary.surplus_units} (${money(summary.surplus_dollars)}) | Shrink -${summary.shrinkage_units} (-${money(summary.shrinkage_dollars)})</div></div>
      </div>` : (canAudit ? `<div class="alert alert-info">Audit KPIs are visible to <strong>Inventory Managers</strong> and <strong>Admins</strong>.</div>` : '');

    const tabsHtml = `${summaryHtml}
      <div class="tabs">
        ${canAudit ? `<button class="tab-btn ${state.auditTab === 'books' ? 'active' : ''}" data-atab="books">Cycle Count Books</button>
        <button class="tab-btn ${state.auditTab === 'ledger' ? 'active' : ''}" data-atab="ledger">Transaction Ledger</button>` : ''}
        ${canChangeLog ? `<button class="tab-btn ${state.auditTab === 'changelog' ? 'active' : ''}" data-atab="changelog">Change Audit Log</button>` : ''}
      </div>`;

    if (state.auditTab === 'books' && canAudit) {
      const books = await api('/api/auditing/books?status_filter=ALL');
      $('#view-content').innerHTML = `${tabsHtml}
        <div class="card"><div class="table-wrap"><table>
          <thead><tr><th>Book #</th><th>Title</th><th>Strategy</th><th>${tip('Mode', 'BLIND hides expected system quantities from counters to prevent bias; VISIBLE displays them.')}</th><th>Progress</th><th>Status</th><th>Actions</th></tr></thead>
          <tbody>${books.length ? books.map((b) => `
            <tr><td>#${b.book_id}</td><td>${esc(b.book_name)}</td><td>${esc(b.strategy)}</td>
            <td>${b.blind_mode ? '<span class="badge badge-indigo">BLIND</span>' : '<span class="badge badge-slate">VISIBLE</span>'}</td>
            <td>${b.counted_items || 0}/${b.total_items}</td><td>${statusBadge(b.status)}</td>
            <td class="flex">
              <button class="btn btn-outline btn-sm" data-openbk="${b.book_id}">${b.status === 'OPEN' ? 'Count' : 'View'}</button>
              ${b.status === 'OPEN' && !(b.counted_items > 0) ? `<button class="btn btn-danger btn-sm" data-canbk="${b.book_id}">Cancel</button>` : ''}
            </td></tr>`).join('') : '<tr><td colspan="7" class="muted">No cycle count books generated yet.</td></tr>'}</tbody>
        </table></div></div>`;
      $('#view-content').querySelectorAll('[data-openbk]').forEach((b) => {
        b.onclick = async () => {
          const data = await api(`/api/auditing/books/${b.dataset.openbk}`);
          const isOpen = data.header.status === 'OPEN';
          const blind = data.header.blind_mode === 1 && isOpen;
          openModal(`Book #${data.header.book_id}: ${data.header.book_name}`, `
            <form id="bk-count-form">
              <table>
                <thead><tr><th>Bin</th><th>SKU</th><th>Product</th><th>Unit</th><th class="text-right">Expected</th><th class="text-right">Physical Count</th></tr></thead>
                <tbody>${data.lines.map((l) => `
                  <tr>
                    <td><code>${esc(l.bin_barcode || '[UNSLOTTED]')}</code></td>
                    <td>#${l.product_id}</td>
                    <td>${esc(l.product_name)}</td>
                    <td><span class="badge badge-slate">${esc(l.unit || 'Unit')}</span></td>
                    <td class="text-right">${l.counted_qty !== null ? `${l.expected_qty} ${esc(l.unit || '')}` : (blind ? '<span class="badge badge-indigo">BLIND</span>' : `${l.live_on_hand} ${esc(l.unit || '')}`)}</td>
                    <td class="text-right">${l.counted_qty !== null ? `${l.counted_qty} ${esc(l.unit || '')}` : (isOpen ? `<div class="flex" style="justify-content:flex-end;"><input type="number" min="0" data-cpid="${l.product_id}" placeholder="Qty" style="max-width:80px;" /><span class="sm muted">${esc(l.unit || '')}</span></div>` : '-')}</td>
                  </tr>`).join('')}</tbody>
              </table>
              ${isOpen ? `<div class="mt-2 text-right"><button class="btn btn-success" type="submit">Submit Counts</button></div>` : ''}
            </form>`);
          if (isOpen) {
            $('#bk-count-form').onsubmit = async (e) => {
              e.preventDefault();
              const counts = [...$('#bk-count-form').querySelectorAll('[data-cpid]')].filter((el) => el.value !== '').map((el) => ({ product_id: Number(el.dataset.cpid), counted_qty: Number(el.value) }));
              try {
                const res = await api(`/api/auditing/books/${b.dataset.openbk}/counts`, { method: 'POST', body: JSON.stringify({ counts }) });
                closeModal(); toast(res.message); renderAuditing();
              } catch (err) { toast(err.message, 'error'); }
            };
          }
        };
      });
      $('#view-content').querySelectorAll('[data-canbk]').forEach((b) => {
        b.onclick = async () => {
          try { await api(`/api/auditing/books/${b.dataset.canbk}/cancel`, { method: 'POST' }); toast('Book cancelled.'); renderAuditing(); }
          catch (err) { toast(err.message, 'error'); }
        };
      });
    } else if (state.auditTab === 'changelog' && canChangeLog) {
      const data = await api('/api/auditing/change-log?limit=200');
      const items = data.items || [];
      const types = data.entity_types || ['INVENTORY', 'PRICING', 'PRODUCT', 'CUSTOMER', 'USER'];
      $('#view-content').innerHTML = `${tabsHtml}
        <div class="card">
          <div class="filter-bar">
            <select id="cl-type">
              <option value="ALL">All Record Types</option>
              ${types.map((t) => `<option value="${t}">${t}</option>`).join('')}
            </select>
            <input id="cl-search" type="search" placeholder="Search operator, ID, action, reason, or field..." />
            <button type="button" class="btn btn-outline btn-sm" id="cl-refresh">Refresh</button>
            <span id="cl-count" class="muted sm"></span>
          </div>
          <div class="table-wrap"><table id="cl-table">
            <thead><tr><th>Timestamp</th><th>Operator</th><th>${tip('Entity', 'Database record category that was modified (Inventory, Pricing, Product, Customer, or User).')}</th><th>Action</th><th>Target</th><th>${tip('Changes', 'Exact field-by-field before → after values recorded atomically with the database change.')}</th><th>${tip('Reason', 'Required explanation for manual stock adjustments and optional justification for other changes.')}</th></tr></thead>
            <tbody></tbody>
          </table></div>
        </div>`;

      const formatDiffs = (changes) => {
        const entries = Object.entries(changes || {});
        if (!entries.length) return '<span class="muted sm">—</span>';
        return `<div class="diff-list">${entries.map(([k, v]) => {
          const oldVal = (v && typeof v === 'object' && 'old' in v) ? v.old : null;
          const newVal = (v && typeof v === 'object' && 'new' in v) ? v.new : v;
          const oStr = oldVal === null || oldVal === undefined ? '∅' : String(oldVal);
          const nStr = newVal === null || newVal === undefined ? '∅' : String(newVal);
          return `<span class="diff-pill">${esc(k)}: ${esc(oStr)} &rarr; ${esc(nStr)}</span>`;
        }).join('')}</div>`;
      };

      const paintLogs = () => {
        const t = $('#cl-type').value;
        const q = $('#cl-search').value.trim().toLowerCase();
        const filtered = items.filter((r) => {
          const matchT = t === 'ALL' || r.entity_type === t;
          const hay = `${r.actor} ${r.actor_role || ''} ${r.entity_type} ${r.entity_id} ${r.action} ${r.reason || ''} ${r.changes_json || ''}`.toLowerCase();
          return matchT && (!q || hay.includes(q));
        });
        $('#cl-count').textContent = `${filtered.length} of ${items.length} event(s)`;
        $('#cl-table tbody').innerHTML = filtered.length ? filtered.map((r) => `
          <tr>
            <td class="sm">${esc(r.created_at)}</td>
            <td><strong>${esc(r.actor)}</strong>${r.actor_role ? `<div class="sm muted">${esc(r.actor_role)}</div>` : ''}</td>
            <td><span class="badge badge-indigo">${esc(r.entity_type)}</span></td>
            <td><span class="badge badge-slate">${esc(r.action)}</span></td>
            <td><code>${esc(r.entity_id)}</code></td>
            <td>${formatDiffs(r.changes)}</td>
            <td class="sm">${esc(r.reason || '—')}</td>
          </tr>`).join('') : '<tr><td colspan="7" class="muted">No audit log events match your filters.</td></tr>';
      };
      paintLogs();
      $('#cl-type').onchange = paintLogs;
      $('#cl-search').oninput = paintLogs;
      $('#cl-refresh').onclick = () => renderAuditing();
    } else if (canAudit) {
      const txns = await api('/api/auditing/transactions?limit=150');
      $('#view-content').innerHTML = `${tabsHtml}
        <div class="card"><div class="table-wrap"><table>
          <thead><tr><th>Timestamp</th><th>Type</th><th>SKU</th><th>Product</th><th class="text-right">${tip('Delta', 'Signed unit quantity change (+ for receipts/surpluses, − for shipments/shrinkage).')}</th><th>Ref</th><th>By</th></tr></thead>
          <tbody>${txns.length ? txns.map((t) => `
            <tr><td class="sm">${esc(t.created_at)}</td><td><span class="badge badge-slate">${esc(t.transaction_type)}</span></td><td>#${t.product_id}</td>
            <td>${esc(t.product_name)}</td><td class="text-right"><strong>${t.quantity_delta >= 0 ? '+' : ''}${t.quantity_delta}</strong></td>
            <td>${esc(t.reference_id || '-')}</td><td>${esc(t.performed_by)}</td></tr>`).join('') : '<tr><td colspan="7" class="muted">No ledger entries yet.</td></tr>'}</tbody>
        </table></div></div>`;
    }

    $('#view-content').querySelectorAll('[data-atab]').forEach((b) => {
      b.onclick = () => { state.auditTab = b.dataset.atab; renderAuditing(); };
    });
    $('#view-content').querySelectorAll('[data-aper]').forEach((b) => {
      b.onclick = () => { state.auditPeriod = b.dataset.aper; renderAuditing(); };
    });
    if (canAudit && $('#au-new-book')) {
      $('#au-new-book').onclick = () => {
        openModal('Generate Cycle Count Book', `
          <form id="new-bk-form">
            <div class="form-row">
              <div class="form-group"><label>Strategy</label><select name="strategy"><option>RANDOM</option><option>ZONE</option><option>ABC</option></select></div>
              <div class="form-group"><label>Max SKUs</label><input name="count" type="number" min="1" value="10" /></div>
            </div>
            <div class="form-group"><label>Book Name (optional)</label><input name="book_name" placeholder="Auto-generated if blank" /></div>
            <div class="form-group flex"><input name="blind_mode" type="checkbox" checked /> <label style="margin:0;">Blind Count Mode (hide system quantities)</label></div>
            <button class="btn btn-primary" type="submit">Generate Book</button>
          </form>`);
        $('#new-bk-form').onsubmit = async (e) => {
          e.preventDefault();
          const fd = new FormData(e.target);
          try {
            const res = await api('/api/auditing/books', { method: 'POST', body: JSON.stringify({ strategy: fd.get('strategy'), count: Number(fd.get('count')), book_name: fd.get('book_name') || null, blind_mode: fd.get('blind_mode') === 'on' }) });
            closeModal(); toast(res.message); renderAuditing();
          } catch (err) { toast(err.message, 'error'); }
        };
      };
    }
  }

  // --- 9. CUSTOMERS & AR ---
  async function renderCustomers() {
    const canAdd = hasPerm('CUSTOMER_MANAGE');
    const canFin = hasPerm('FINANCE_MANAGE');
    const canKpi = hasPerm('FINANCE_KPI');
    $('#topbar-actions').innerHTML = canAdd ? `<button class="btn btn-primary btn-sm" id="cust-add-btn">+ New Customer</button>` : '';
    const [rows, kpis] = await Promise.all([
      api('/api/customers'),
      canKpi ? api(`/api/customers/kpis?period=${state.customersPeriod}`) : Promise.resolve(null),
    ]);

    const kpiHtml = kpis ? `
      ${renderPeriodBar(state.customersPeriod, 'data-cper', kpis.date_range)}
      <div class="kpi-grid">
        <div class="kpi-card"><div class="kpi-label">Collected Payments</div><div class="kpi-value">${money(kpis.collected_payments)}</div><div class="kpi-sub">${kpis.payment_count} payment(s) ${kpis.yoy_comparison ? yoyChip(kpis.yoy_comparison.collected_delta_pct) : ''}</div></div>
        <div class="kpi-card"><div class="kpi-label">Total Unpaid Balance</div><div class="kpi-value">${money(kpis.total_unpaid_balance)}</div><div class="kpi-sub">${kpis.credit_utilization_pct.toFixed(1)}% of ${money(kpis.total_credit_limit)} limit</div></div>
        <div class="kpi-card"><div class="kpi-label">High-Risk Accounts (&ge;80%)</div><div class="kpi-value">${kpis.high_risk_count}</div><div class="kpi-sub">of ${kpis.customer_count} total customer(s)</div></div>
      </div>` : '';

    $('#view-content').innerHTML = `${kpiHtml}
      <div class="card">
        <div class="filter-bar">
          <input id="cust-search" type="search" placeholder="Search Account # or Customer Name..." />
          <select id="cust-filter">
            <option value="ALL">All Accounts</option>
            <option value="HIGH_RISK">High Risk (&ge;80% Util)</option>
            <option value="WITH_BALANCE">With Unpaid Balance</option>
            <option value="PAID">Paid / $0 Balance</option>
          </select>
          <span id="cust-count" class="muted sm"></span>
        </div>
        <div class="table-wrap"><table id="cust-table">
          <thead><tr><th>Acct #</th><th>Customer &amp; Contact</th><th class="text-right">Balance</th><th class="text-right">Limit</th><th>${tip('Utilization', 'Unpaid balance as a percentage of approved credit limit (80%+ flagged High Risk).')}</th><th>Last Payment</th><th>Actions</th></tr></thead>
          <tbody></tbody>
        </table></div>
      </div>`;

    const paintCust = () => {
      const q = $('#cust-search').value.trim().toLowerCase();
      const mode = $('#cust-filter').value;
      const filtered = rows.filter((c) => {
        const matchQ = !q || `${c.account_number} ${c.customer_name} ${c.primary_contact_name || ''} ${c.email || ''} ${c.phone || ''}`.toLowerCase().includes(q);
        const util = c.credit_limit > 0 ? (c.unpaid_balance / c.credit_limit) * 100 : 0;
        const matchM = mode === 'ALL'
          || (mode === 'HIGH_RISK' && util >= 80)
          || (mode === 'WITH_BALANCE' && c.unpaid_balance > 0)
          || (mode === 'PAID' && c.unpaid_balance <= 0);
        return matchQ && matchM;
      });
      $('#cust-count').textContent = `${filtered.length} of ${rows.length} customer(s)`;
      $('#cust-table tbody').innerHTML = filtered.length ? filtered.map((c) => {
        const pct = c.credit_limit > 0 ? Math.min(100, Math.round((c.unpaid_balance / c.credit_limit) * 100)) : 0;
        const color = pct >= 80 ? 'var(--rose)' : (pct >= 50 ? 'var(--amber)' : 'var(--emerald)');
        const subMeta = [c.primary_contact_name, c.phone, c.billing_terms].filter(Boolean).join(' · ');
        return `<tr>
          <td><strong>#${c.account_number}</strong></td>
          <td><strong>${esc(c.customer_name)}</strong>${subMeta ? `<div class="sm muted">${esc(subMeta)}</div>` : ''}</td>
          <td class="text-right">${money(c.unpaid_balance)}</td><td class="text-right">${money(c.credit_limit)}</td>
          <td><div class="progress-track"><div class="progress-fill" style="width:${pct}%;background:${color};"></div></div><div class="sm muted">${pct}%</div></td>
          <td>${esc(c.last_payment_date || 'N/A')}</td>
          <td class="flex wrap">
            <button class="btn btn-outline btn-sm" data-crm="${c.account_number}">CRM Profile</button>
            ${canFin ? `
              <button class="btn btn-success btn-sm" data-pay="${c.account_number}">Pay</button>
              <button class="btn btn-outline btn-sm" data-hist="${c.account_number}">History</button>
              <button class="btn btn-outline btn-sm" data-lim="${c.account_number}">Limit</button>` : ''}
          </td>
        </tr>`;
      }).join('') : '<tr><td colspan="7" class="muted">No matching customers found.</td></tr>';

      $('#cust-table').querySelectorAll('[data-crm]').forEach((b) => {
        b.onclick = () => { state.selectedCrmAccount = Number(b.dataset.crm); navigate('crm'); };
      });

      if (canFin) {
        $('#cust-table').querySelectorAll('[data-pay]').forEach((b) => {
          b.onclick = async () => {
            let pms = [];
            try { pms = await api(`/api/customers/${b.dataset.pay}/payment-methods`); } catch {}
            openModal(`Record Payment — Acct #${b.dataset.pay}`, `
              <form id="pay-form">
                <div class="form-group"><label>Payment Amount ($)</label><input name="amount" type="number" step="0.01" min="0.01" required /></div>
                <div class="form-group"><label>Payment Method</label>
                  <select name="method_choice">
                    ${pms.map((m) => `<option value="id:${m.method_id}" ${m.is_default ? 'selected' : ''}>${esc(m.display_label)}</option>`).join('')}
                    <option value="sum:Check">Check</option>
                    <option value="sum:Wire Transfer">Wire Transfer</option>
                    <option value="sum:Cash">Cash</option>
                  </select>
                </div>
                <button class="btn btn-success" type="submit">Apply Payment</button>
              </form>`);
            $('#pay-form').onsubmit = async (e) => {
              e.preventDefault();
              const fd = new FormData(e.target);
              const choice = String(fd.get('method_choice') || '');
              const body = { payment_amount: Number(fd.get('amount')) };
              if (choice.startsWith('id:')) body.payment_method_id = Number(choice.slice(3));
              else if (choice.startsWith('sum:')) body.payment_method_summary = choice.slice(4);
              try {
                const res = await api(`/api/customers/${b.dataset.pay}/payments`, { method: 'POST', body: JSON.stringify(body) });
                closeModal(); toast(res.message); renderCustomers();
              } catch (err) { toast(err.message, 'error'); }
            };
          };
        });
        $('#cust-table').querySelectorAll('[data-hist]').forEach((b) => {
          b.onclick = async () => {
            const hist = await api(`/api/customers/${b.dataset.hist}/payments`);
            openModal(`Payment History — Acct #${b.dataset.hist}`, hist.length ? `
              <table><thead><tr><th>ID</th><th>Date</th><th>Method</th><th class="text-right">Amount</th><th>Recorded By</th></tr></thead>
              <tbody>${hist.map((p) => `<tr><td>${p.payment_id}</td><td>${esc(p.payment_date)}</td><td>${esc(p.payment_method_summary || '—')}</td><td class="text-right">${money(p.payment_amount)}</td><td>${esc(p.recorded_by)}</td></tr>`).join('')}</tbody></table>`
              : '<div class="muted">No payments recorded for this account.</div>');
          };
        });
        $('#cust-table').querySelectorAll('[data-lim]').forEach((b) => {
          b.onclick = () => {
            openModal(`Update Credit Limit — Acct #${b.dataset.lim}`, `
              <form id="lim-form">
                <div class="form-group"><label>New Credit Limit ($)</label><input name="limit" type="number" min="0" step="1" required /></div>
                <div class="form-group"><label>Reason for Change (logged in Change Audit Trail)</label><input name="reason" placeholder="e.g. Annual credit review" /></div>
                <button class="btn btn-primary" type="submit">Update Limit</button>
              </form>`);
            $('#lim-form').onsubmit = async (e) => {
              e.preventDefault();
              const fd = new FormData(e.target);
              try {
                const res = await api(`/api/customers/${b.dataset.lim}/credit-limit`, { method: 'PATCH', body: JSON.stringify({ credit_limit: Number(fd.get('limit')), reason: fd.get('reason') || null }) });
                closeModal(); toast(res.message); renderCustomers();
              } catch (err) { toast(err.message, 'error'); }
            };
          };
        });
      }
    };
    paintCust();
    $('#cust-search').oninput = paintCust;
    $('#cust-filter').onchange = paintCust;
    $('#view-content').querySelectorAll('[data-cper]').forEach((b) => {
      b.onclick = () => { state.customersPeriod = b.dataset.cper; renderCustomers(); };
    });

    if (canAdd) {
      $('#cust-add-btn').onclick = () => {
        openModal('Add Customer Account', `
          <form id="cust-form">
            <div class="form-group"><label>Customer Name</label><input name="customer_name" required /></div>
            <div class="form-group"><label>Credit Limit ($)</label><input name="credit_limit" type="number" min="0" step="1" required /></div>
            <button class="btn btn-primary" type="submit">Create Account</button>
          </form>`);
        $('#cust-form').onsubmit = async (e) => {
          e.preventDefault();
          const fd = new FormData(e.target);
          try {
            const res = await api('/api/customers', { method: 'POST', body: JSON.stringify({ customer_name: fd.get('customer_name'), credit_limit: Number(fd.get('credit_limit')) }) });
            closeModal(); toast(res.message); renderCustomers();
          } catch (err) { toast(err.message, 'error'); }
        };
      };
    }
  }

  // --- 9B. CUSTOMER SERVICE & CRM PROFILE ---
  async function renderCustomerService() {
    const canManage = hasPerm('CRM_MANAGE') || hasPerm('CUSTOMER_MANAGE');
    const canVault = hasPerm('PAYMENT_METHODS_MANAGE') || hasPerm('FINANCE_MANAGE');
    const canSeeVault = hasPerm('CRM_VIEW') || hasPerm('FINANCE_MANAGE');
    $('#topbar-actions').innerHTML = canManage ? `<button class="btn btn-primary btn-sm" id="crm-new-cust">+ New Customer</button>` : '';

    const customersList = await api('/api/customers');
    if (!customersList.length) {
      $('#view-content').innerHTML = `<div class="card muted">No customer accounts exist yet. Create one to manage CRM profiles.</div>`;
      return;
    }
    if (!state.selectedCrmAccount || !customersList.some((c) => c.account_number === state.selectedCrmAccount)) {
      state.selectedCrmAccount = customersList[0].account_number;
    }

    const acct = state.selectedCrmAccount;
    const p = await api(`/api/customers/${acct}/crm`);
    const custItems = customersList.map((c) => ({
      value: String(c.account_number),
      label: `#${c.account_number} — ${c.customer_name}`,
      meta: c.primary_contact_name || c.billing_terms || '',
      searchText: `${c.account_number} ${c.customer_name} ${c.primary_contact_name || ''} ${c.email || ''}`.toLowerCase(),
    }));

    const billingTerms = p.valid_billing_terms || ['Net 30', 'Net 15', 'Net 60', 'Due on Receipt', 'COD'];
    $('#view-content').innerHTML = `
      <div class="card">
        <div class="flex-between wrap">
          <div style="flex:1;min-width:260px;max-width:460px;">
            <label class="sm muted" style="display:block;margin-bottom:4px;">Select Customer Account</label>
            <div id="crm-switcher"></div>
          </div>
          <div class="flex wrap">
            <div class="badge badge-slate">Terms: ${esc(p.billing_terms)}</div>
            <div class="badge badge-indigo">Limit: ${money(p.credit_limit)}</div>
            <div class="badge ${p.unpaid_balance > 0 ? 'badge-amber' : 'badge-emerald'}">Balance: ${money(p.unpaid_balance)}</div>
            <div class="badge badge-emerald">Avail: ${money(p.available_credit)}</div>
          </div>
        </div>
      </div>

      <div class="grid-2">
        <div class="card">
          <div class="card-header"><h3 class="card-title">Contact &amp; Account Profile</h3><span class="sm muted">Account #${p.account_number}</span></div>
          <form id="crm-profile-form">
            <div class="form-row">
              <div class="form-group"><label>Customer Name</label><input name="customer_name" value="${esc(p.customer_name)}" ${canManage ? 'required' : 'disabled'} /></div>
              <div class="form-group"><label>Primary Contact</label><input name="primary_contact_name" value="${esc(p.primary_contact_name || '')}" ${canManage ? '' : 'disabled'} /></div>
            </div>
            <div class="form-row">
              <div class="form-group"><label>Phone</label><input name="phone" value="${esc(p.phone || '')}" ${canManage ? '' : 'disabled'} /></div>
              <div class="form-group"><label>Fax</label><input name="fax" value="${esc(p.fax || '')}" ${canManage ? '' : 'disabled'} /></div>
            </div>
            <div class="form-row">
              <div class="form-group"><label>Email</label><input name="email" type="email" value="${esc(p.email || '')}" ${canManage ? '' : 'disabled'} /></div>
              <div class="form-group"><label>Billing Terms</label>
                <select name="billing_terms" ${canManage ? '' : 'disabled'}>
                  ${billingTerms.map((t) => `<option value="${esc(t)}" ${p.billing_terms === t ? 'selected' : ''}>${esc(t)}</option>`).join('')}
                </select>
              </div>
            </div>
            <div class="form-group"><label>Internal Service Notes</label><textarea name="crm_notes" rows="2" ${canManage ? '' : 'disabled'}>${esc(p.crm_notes || '')}</textarea></div>
            ${canManage ? `<button type="submit" class="btn btn-primary btn-sm">Save Profile</button>` : ''}
          </form>
        </div>

        <div class="card">
          <div class="card-header">
            <h3 class="card-title">Delivery &amp; Billing Addresses</h3>
            ${canManage ? `<button type="button" class="btn btn-outline btn-sm" id="crm-add-addr">+ Add Address</button>` : ''}
          </div>
          ${p.addresses.length ? p.addresses.map((a) => `
            <div class="cap-meter mb-1">
              <div class="flex-between">
                <div>${statusBadge(a.address_type)} ${a.is_default ? '<span class="badge badge-emerald">DEFAULT</span>' : ''} <strong>${esc(a.label)}</strong></div>
                ${canManage ? `<div class="flex">
                  ${!a.is_default ? `<button type="button" class="btn btn-outline btn-sm" data-adef="${a.address_id}">Set Default</button>` : ''}
                  <button type="button" class="btn btn-outline btn-sm" data-aedit="${a.address_id}">Edit</button>
                  <button type="button" class="btn btn-danger btn-sm" data-adel="${a.address_id}">&times;</button>
                </div>` : ''}
              </div>
              <div class="sm mt-1">${a.recipient_name ? `<strong>${esc(a.recipient_name)}</strong> · ` : ''}${esc(a.street_line1)}${a.street_line2 ? `, ${esc(a.street_line2)}` : ''}, ${esc(a.city)}, ${esc(a.state)} ${esc(a.postal_code)}</div>
              ${a.delivery_instructions ? `<div class="sm muted mt-1">Note: ${esc(a.delivery_instructions)}</div>` : ''}
            </div>`).join('') : '<div class="muted sm">No addresses on file yet.</div>'}
        </div>
      </div>

      ${canSeeVault ? `
      <div class="card">
        <div class="card-header">
          <h3 class="card-title">Tokenized Payment Methods Vault</h3>
          ${canVault ? `<button type="button" class="btn btn-outline btn-sm" id="crm-add-pm">+ Add Tokenized Method</button>` : ''}
        </div>
        <div class="explainer-box">
          <strong>PCI-DSS &amp; NACHA Safe Storage:</strong> This vault stores <strong>opaque processor tokens</strong> and 4-digit last4 masks only.
          Raw credit card PANs and bank account/routing numbers are actively rejected by the API.
        </div>
        <div class="table-wrap"><table>
          <thead><tr><th>Type</th><th>Brand / Bank</th><th>Last 4</th><th>${tip('Processor Token', 'Opaque payment processor reference token stored instead of raw card or bank account numbers.')}</th><th>Expires</th><th>Status</th>${canVault ? '<th>Actions</th>' : ''}</tr></thead>
          <tbody>${p.payment_methods.length ? p.payment_methods.map((m) => `
            <tr>
              <td>${statusBadge(m.method_type)}</td>
              <td><strong>${esc(m.provider_brand)}</strong>${m.billing_name ? `<div class="sm muted">${esc(m.billing_name)}</div>` : ''}</td>
              <td>•••• ${esc(m.masked_last4)}</td>
              <td><code>${esc(m.processor_token)}</code></td>
              <td>${m.exp_month && m.exp_year ? `${String(m.exp_month).padStart(2, '0')}/${m.exp_year}` : '—'}</td>
              <td>${m.is_default ? '<span class="badge badge-emerald">DEFAULT</span>' : '<span class="muted sm">—</span>'}</td>
              ${canVault ? `<td class="flex">
                ${!m.is_default ? `<button type="button" class="btn btn-outline btn-sm" data-pmdef="${m.method_id}">Default</button>` : ''}
                <button type="button" class="btn btn-danger btn-sm" data-pmdel="${m.method_id}">Revoke</button>
              </td>` : ''}
            </tr>`).join('') : '<tr><td colspan="7" class="muted">No tokenized payment methods stored for this account.</td></tr>'}</tbody>
        </table></div>
      </div>` : ''}

      <div class="grid-2">
        <div class="card">
          <h3 class="card-title mb-1">Recent Orders</h3>
          <div class="table-wrap"><table>
            <thead><tr><th>INV #</th><th>Date</th><th>Status</th><th class="text-right">Total</th></tr></thead>
            <tbody>${p.recent_orders.length ? p.recent_orders.map((o) => `
              <tr>
                <td><button type="button" class="btn btn-outline btn-sm" data-crm-inv="${o.invoice_number}">#${o.invoice_number}</button></td>
                <td>${esc(o.order_date)}${o.ship_to_address ? `<div class="sm muted">${esc(o.ship_to_address.slice(0, 42))}</div>` : ''}</td>
                <td>${statusBadge(o.order_status)}</td>
                <td class="text-right">${money(o.order_total)}</td>
              </tr>`).join('') : '<tr><td colspan="4" class="muted">No orders yet.</td></tr>'}</tbody>
          </table></div>
        </div>
        <div class="card">
          <h3 class="card-title mb-1">Recent Payments</h3>
          <div class="table-wrap"><table>
            <thead><tr><th>Date</th><th>Method</th><th class="text-right">Amount</th><th>By</th></tr></thead>
            <tbody>${p.recent_payments.length ? p.recent_payments.map((py) => `
              <tr>
                <td>${esc(py.payment_date)}</td>
                <td>${esc(py.payment_method_summary || '—')}</td>
                <td class="text-right">${money(py.payment_amount)}</td>
                <td>${esc(py.recorded_by)}</td>
              </tr>`).join('') : '<tr><td colspan="4" class="muted">No payments yet.</td></tr>'}</tbody>
          </table></div>
        </div>
      </div>`;

    createSearchSelect({
      container: $('#crm-switcher'),
      items: custItems,
      placeholder: 'Search account # or customer name...',
      initialValue: String(acct),
      onSelect: (val) => {
        if (val) {
          state.selectedCrmAccount = Number(val);
          renderCustomerService();
        }
      },
    });

    $('#view-content').querySelectorAll('[data-crm-inv]').forEach((b) => {
      b.onclick = () => showInvoiceModal(b.dataset.crmInv);
    });

    if (canManage) {
      if ($('#crm-new-cust')) {
        $('#crm-new-cust').onclick = () => {
          openModal('Add Customer Account', `
            <form id="crm-newcust-form">
              <div class="form-row">
                <div class="form-group"><label>Customer Name</label><input name="customer_name" required /></div>
                <div class="form-group"><label>Credit Limit ($)</label><input name="credit_limit" type="number" min="0" step="1" value="10000" required /></div>
              </div>
              <div class="form-row">
                <div class="form-group"><label>Primary Contact</label><input name="primary_contact_name" /></div>
                <div class="form-group"><label>Phone</label><input name="phone" /></div>
                <div class="form-group"><label>Email</label><input name="email" type="email" /></div>
              </div>
              <button class="btn btn-primary" type="submit">Create Account</button>
            </form>`);
          $('#crm-newcust-form').onsubmit = async (e) => {
            e.preventDefault();
            const fd = new FormData(e.target);
            try {
              const res = await api('/api/customers', {
                method: 'POST',
                body: JSON.stringify({
                  customer_name: fd.get('customer_name'),
                  credit_limit: Number(fd.get('credit_limit')),
                  primary_contact_name: fd.get('primary_contact_name') || null,
                  phone: fd.get('phone') || null,
                  email: fd.get('email') || null,
                }),
              });
              state.selectedCrmAccount = res.customer.account_number;
              closeModal(); toast(res.message); renderCustomerService();
            } catch (err) { toast(err.message, 'error'); }
          };
        };
      }
      $('#crm-profile-form').onsubmit = async (e) => {
        e.preventDefault();
        const fd = new FormData(e.target);
        try {
          const res = await api(`/api/customers/${acct}/crm`, {
            method: 'PATCH',
            body: JSON.stringify(Object.fromEntries(fd.entries())),
          });
          toast(res.message); renderCustomerService();
        } catch (err) { toast(err.message, 'error'); }
      };

      const openAddrModal = (existing = null) => {
        openModal(existing ? `Edit Address — ${existing.label}` : 'Add Customer Address', `
          <form id="crm-addr-form">
            <div class="form-row">
              <div class="form-group"><label>Type</label>
                <select name="address_type">
                  <option value="DELIVERY" ${!existing || existing.address_type === 'DELIVERY' ? 'selected' : ''}>DELIVERY</option>
                  <option value="BILLING" ${existing && existing.address_type === 'BILLING' ? 'selected' : ''}>BILLING</option>
                </select>
              </div>
              <div class="form-group"><label>Label</label><input name="label" value="${esc(existing?.label || '')}" placeholder="e.g. Main Yard, HQ Office" required /></div>
              <div class="form-group"><label>Recipient / Attention</label><input name="recipient_name" value="${esc(existing?.recipient_name || '')}" /></div>
            </div>
            <div class="form-row">
              <div class="form-group"><label>Street Line 1</label><input name="street_line1" value="${esc(existing?.street_line1 || '')}" required /></div>
              <div class="form-group"><label>Street Line 2</label><input name="street_line2" value="${esc(existing?.street_line2 || '')}" /></div>
            </div>
            <div class="form-row">
              <div class="form-group"><label>City</label><input name="city" value="${esc(existing?.city || '')}" required /></div>
              <div class="form-group"><label>State</label><input name="state" value="${esc(existing?.state || '')}" required /></div>
              <div class="form-group"><label>Postal Code</label><input name="postal_code" value="${esc(existing?.postal_code || '')}" required /></div>
            </div>
            <div class="form-group"><label>Delivery Instructions</label><input name="delivery_instructions" value="${esc(existing?.delivery_instructions || '')}" placeholder="Gate code, forklift note, hours..." /></div>
            <label class="flex sm mb-2"><input type="checkbox" name="is_default" ${existing?.is_default ? 'checked' : ''} /> Set as default for this address type</label>
            <button type="submit" class="btn btn-primary">${existing ? 'Save Address' : 'Add Address'}</button>
          </form>`);
        $('#crm-addr-form').onsubmit = async (e) => {
          e.preventDefault();
          const fd = new FormData(e.target);
          const body = {
            address_type: fd.get('address_type'),
            label: fd.get('label'),
            recipient_name: fd.get('recipient_name') || null,
            street_line1: fd.get('street_line1'),
            street_line2: fd.get('street_line2') || null,
            city: fd.get('city'),
            state: fd.get('state'),
            postal_code: fd.get('postal_code'),
            delivery_instructions: fd.get('delivery_instructions') || null,
            is_default: fd.get('is_default') === 'on',
          };
          try {
            const res = await api(
              existing ? `/api/customers/${acct}/addresses/${existing.address_id}` : `/api/customers/${acct}/addresses`,
              { method: existing ? 'PUT' : 'POST', body: JSON.stringify(body) }
            );
            closeModal(); toast(res.message); renderCustomerService();
          } catch (err) { toast(err.message, 'error'); }
        };
      };
      $('#crm-add-addr').onclick = () => openAddrModal(null);
      $('#view-content').querySelectorAll('[data-aedit]').forEach((b) => {
        b.onclick = () => openAddrModal(p.addresses.find((a) => a.address_id == b.dataset.aedit));
      });
      $('#view-content').querySelectorAll('[data-adef]').forEach((b) => {
        b.onclick = async () => {
          try {
            const res = await api(`/api/customers/${acct}/addresses/${b.dataset.adef}`, { method: 'PUT', body: JSON.stringify({ is_default: true }) });
            toast(res.message); renderCustomerService();
          } catch (err) { toast(err.message, 'error'); }
        };
      });
      $('#view-content').querySelectorAll('[data-adel]').forEach((b) => {
        b.onclick = async () => {
          if (!confirm('Delete this address?')) return;
          try {
            const res = await api(`/api/customers/${acct}/addresses/${b.dataset.adel}`, { method: 'DELETE' });
            toast(res.message); renderCustomerService();
          } catch (err) { toast(err.message, 'error'); }
        };
      });
    }

    if (canVault && $('#crm-add-pm')) {
      $('#crm-add-pm').onclick = () => {
        openModal('Add Tokenized Payment Method', `
          <form id="crm-pm-form">
            <div class="alert alert-info sm">Enter ONLY the 4-digit last4 mask. Processor token auto-generates if left blank.</div>
            <div class="form-row">
              <div class="form-group"><label>Method Type</label>
                <select name="method_type" id="pm-type-sel"><option value="CREDIT_CARD">CREDIT_CARD</option><option value="ACH">ACH</option></select>
              </div>
              <div class="form-group"><label>Brand / Bank</label><input name="provider_brand" placeholder="Visa, Mastercard, Chase ACH" required /></div>
              <div class="form-group"><label>Last 4 Digits Only</label><input name="masked_last4" maxlength="4" pattern="[0-9]{4}" placeholder="4242" required /></div>
            </div>
            <div class="form-row" id="pm-exp-row">
              <div class="form-group"><label>Exp Month</label><input name="exp_month" type="number" min="1" max="12" value="12" /></div>
              <div class="form-group"><label>Exp Year</label><input name="exp_year" type="number" min="2024" max="2100" value="2028" /></div>
            </div>
            <div class="form-row">
              <div class="form-group"><label>Billing Name</label><input name="billing_name" value="${esc(p.customer_name)}" /></div>
              <div class="form-group"><label>Processor Token (optional)</label><input name="processor_token" placeholder="Auto-generated if blank" /></div>
            </div>
            <label class="flex sm mb-2"><input type="checkbox" name="is_default" /> Set as default payment method</label>
            <button type="submit" class="btn btn-primary">Save Tokenized Method</button>
          </form>`);
        $('#pm-type-sel').onchange = (e) => {
          $('#pm-exp-row').classList.toggle('hidden', e.target.value !== 'CREDIT_CARD');
        };
        $('#crm-pm-form').onsubmit = async (e) => {
          e.preventDefault();
          const fd = new FormData(e.target);
          const mtype = fd.get('method_type');
          try {
            const res = await api(`/api/customers/${acct}/payment-methods`, {
              method: 'POST',
              body: JSON.stringify({
                method_type: mtype,
                provider_brand: fd.get('provider_brand'),
                masked_last4: fd.get('masked_last4'),
                processor_token: fd.get('processor_token') || null,
                exp_month: mtype === 'CREDIT_CARD' ? Number(fd.get('exp_month')) : null,
                exp_year: mtype === 'CREDIT_CARD' ? Number(fd.get('exp_year')) : null,
                billing_name: fd.get('billing_name') || null,
                is_default: fd.get('is_default') === 'on',
              }),
            });
            closeModal(); toast(res.message); renderCustomerService();
          } catch (err) { toast(err.message, 'error'); }
        };
      };
      $('#view-content').querySelectorAll('[data-pmdef]').forEach((b) => {
        b.onclick = async () => {
          try {
            const res = await api(`/api/customers/${acct}/payment-methods/${b.dataset.pmdef}/default`, { method: 'PATCH' });
            toast(res.message); renderCustomerService();
          } catch (err) { toast(err.message, 'error'); }
        };
      });
      $('#view-content').querySelectorAll('[data-pmdel]').forEach((b) => {
        b.onclick = async () => {
          if (!confirm('Revoke this tokenized payment method?')) return;
          try {
            const res = await api(`/api/customers/${acct}/payment-methods/${b.dataset.pmdel}`, { method: 'DELETE' });
            toast(res.message); renderCustomerService();
          } catch (err) { toast(err.message, 'error'); }
        };
      });
    }
  }

  // --- 10. USERS & ROLES / TEAM / MY ACCOUNT ---
  async function renderUsers() {
    const data = await api('/api/users');
    const isAdmin = data.can_manage_all;
    const isMgr = data.can_reset_team && !isAdmin;
    $('#topbar-actions').innerHTML = isAdmin ? `<button class="btn btn-primary btn-sm" id="usr-add-btn">+ New User</button>` : '';

    const ownPwCard = `
      <div class="card">
        <h3 class="card-title mb-1">Change My Password</h3>
        <div class="sm muted mb-2">Logged in as <strong>${esc(state.user.username)}</strong> [${esc(state.user.role)}]</div>
        <form id="own-pw-form" class="form-row">
          <input name="current_password" type="password" placeholder="Current password" required />
          <input name="new_password" type="password" minlength="4" placeholder="New password (min 4 chars)" required />
          <button class="btn btn-primary" type="submit" style="max-width:190px;">Update My Password</button>
        </form>
      </div>`;

    const directoryCard = (isAdmin || isMgr) ? `
      <div class="card">
        <div class="card-header">
          <h3 class="card-title">${isAdmin ? 'All Operator Accounts' : `Department Team Accounts (${data.managed_roles.join(', ')})`}</h3>
          <span class="sm muted">${isMgr ? 'Managers can reset team passwords only.' : 'Full RBAC administration'}</span>
        </div>
        <div class="filter-bar">
          <input id="usr-search" type="search" placeholder="Search ID, username, or name..." />
          <select id="usr-role-filter">
            <option value="ALL">All Roles</option>
            ${data.valid_roles.map((r) => `<option value="${r}">${r}</option>`).join('')}
          </select>
          <select id="usr-status-filter">
            <option value="all">All Statuses</option>
            <option value="active">Active</option>
            <option value="inactive">Inactive</option>
          </select>
        </div>
        <div class="table-wrap"><table id="usr-table">
          <thead><tr><th>ID</th><th>Username</th><th>Full Name</th><th>${tip('Role', 'Assigned RBAC role controlling which pages, KPIs, pricing, and approval controls this operator can access.')}</th><th>Status</th><th>Actions</th></tr></thead>
          <tbody></tbody>
        </table></div>
      </div>` : '';

    const displayCard = `
      <div class="card" id="usr-display-card">
        <div class="card-header">
          <h3 class="card-title">Display &amp; Accessibility Preferences</h3>
          <span class="sm muted">Saved to your operator profile</span>
        </div>
        ${buildDisplaySettingsMarkup()}
      </div>`;

    $('#view-content').innerHTML = `${ownPwCard}${displayCard}${directoryCard}`;
    bindDisplaySettingsHandlers($('#usr-display-card'));

    $('#own-pw-form').onsubmit = async (e) => {
      e.preventDefault();
      const fd = new FormData(e.target);
      try {
        const res = await api('/api/auth/change-password', {
          method: 'POST',
          body: JSON.stringify({ current_password: fd.get('current_password'), new_password: fd.get('new_password') }),
        });
        e.target.reset();
        toast(res.message);
      } catch (err) { toast(err.message, 'error'); }
    };

    if (isAdmin || isMgr) {
      const paintUsers = () => {
        const q = $('#usr-search').value.trim().toLowerCase();
        const rf = $('#usr-role-filter').value;
        const sf = $('#usr-status-filter').value;
        const filtered = data.users.filter((u) => {
          const matchQ = !q || String(u.user_id).includes(q) || u.username.toLowerCase().includes(q) || u.full_name.toLowerCase().includes(q);
          const matchR = rf === 'ALL' || u.role === rf;
          const matchS = sf === 'all' || (sf === 'active' && u.is_active === 1) || (sf === 'inactive' && u.is_active === 0);
          return matchQ && matchR && matchS;
        });
        $('#usr-table tbody').innerHTML = filtered.length ? filtered.map((u) => `
          <tr>
            <td>${u.user_id}</td><td><strong>${esc(u.username)}</strong></td><td>${esc(u.full_name)}</td>
            <td><span class="badge badge-indigo">${esc(u.role)}</span></td>
            <td>${statusBadge(u.is_active ? 'ACTIVE' : 'INACTIVE')}</td>
            <td class="flex">
              <button class="btn btn-outline btn-sm" data-upw="${esc(u.username)}">Password</button>
              ${isAdmin ? `
                <button class="btn btn-outline btn-sm" data-urole="${esc(u.username)}">Role</button>
                <button class="btn ${u.is_active ? 'btn-danger' : 'btn-success'} btn-sm" data-uact="${esc(u.username)}" data-val="${u.is_active ? '0' : '1'}">${u.is_active ? 'Disable' : 'Enable'}</button>` : ''}
            </td>
          </tr>`).join('') : '<tr><td colspan="6" class="muted">No matching users found.</td></tr>';

        $('#usr-table').querySelectorAll('[data-upw]').forEach((b) => {
          b.onclick = () => {
            openModal(`Reset Password — ${b.dataset.upw}`, `
              <form id="pw-form">
                <div class="form-group"><label>New Password (min 4 chars)</label><input name="new_password" type="password" minlength="4" required /></div>
                <button class="btn btn-primary" type="submit">Update Password</button>
              </form>`);
            $('#pw-form').onsubmit = async (e) => {
              e.preventDefault();
              try {
                await api(`/api/users/${encodeURIComponent(b.dataset.upw)}/password`, { method: 'PATCH', body: JSON.stringify({ new_password: new FormData(e.target).get('new_password') }) });
                closeModal(); toast('Password updated.');
              } catch (err) { toast(err.message, 'error'); }
            };
          };
        });
        if (isAdmin) {
          $('#usr-table').querySelectorAll('[data-urole]').forEach((b) => {
            b.onclick = () => {
              openModal(`Change Role — ${b.dataset.urole}`, `
                <form id="role-form">
                  <div class="form-group"><label>Role</label><select name="role">${data.valid_roles.map((r) => `<option>${r}</option>`).join('')}</select></div>
                  <button class="btn btn-primary" type="submit">Save Role</button>
                </form>`);
              $('#role-form').onsubmit = async (e) => {
                e.preventDefault();
                try {
                  await api(`/api/users/${encodeURIComponent(b.dataset.urole)}/role`, { method: 'PATCH', body: JSON.stringify({ role: new FormData(e.target).get('role') }) });
                  closeModal(); toast('Role updated.'); renderUsers();
                } catch (err) { toast(err.message, 'error'); }
              };
            };
          });
          $('#usr-table').querySelectorAll('[data-uact]').forEach((b) => {
            b.onclick = async () => {
              try {
                await api(`/api/users/${encodeURIComponent(b.dataset.uact)}/active`, { method: 'PATCH', body: JSON.stringify({ is_active: b.dataset.val === '1' }) });
                toast('Status updated.'); renderUsers();
              } catch (err) { toast(err.message, 'error'); }
            };
          });
        }
      };
      paintUsers();
      $('#usr-search').oninput = paintUsers;
      $('#usr-role-filter').onchange = paintUsers;
      $('#usr-status-filter').onchange = paintUsers;
    }

    if (isAdmin && $('#usr-add-btn')) {
      $('#usr-add-btn').onclick = () => {
        openModal('Create Operator Account', `
          <form id="usr-form">
            <div class="form-row">
              <div class="form-group"><label>Username</label><input name="username" required /></div>
              <div class="form-group"><label>Full Name</label><input name="full_name" required /></div>
            </div>
            <div class="form-row">
              <div class="form-group"><label>Role</label><select name="role">${data.valid_roles.map((r) => `<option>${r}</option>`).join('')}</select></div>
              <div class="form-group"><label>Password (min 4 chars)</label><input name="password" type="password" minlength="4" required /></div>
            </div>
            <button class="btn btn-primary" type="submit">Create User</button>
          </form>`);
        $('#usr-form').onsubmit = async (e) => {
          e.preventDefault();
          try {
            await api('/api/users', { method: 'POST', body: JSON.stringify(Object.fromEntries(new FormData(e.target).entries())) });
            closeModal(); toast('User created.'); renderUsers();
          } catch (err) { toast(err.message, 'error'); }
        };
      };
    }
  }

  // --- Bootstrap Session ---
  (async () => {
    if (!state.token) return;
    try {
      const me = await api('/api/auth/me');
      await enterApp(me.user, me.permissions);
    } catch {
      logout();
    }
  })();
})();
