/* WMS Simulator v2.0 — Self-Contained Vanilla JS SPA */
(() => {
  'use strict';

  const state = {
    token: localStorage.getItem('wms_token') || null,
    user: null,
    permissions: [],
    activeView: null,
    cart: [],
    catalogTab: 'products',
    purchasingTab: 'low-stock',
    warehouseFilter: 'all',
    auditTab: 'books',
  };

  const NAV_DEFS = [
    { id: 'dashboard', label: 'Dashboard', subtitle: 'Executive KPI overview & financial trends', perms: ['ANALYTICS'] },
    { id: 'quotes', label: 'Quote & Cart', subtitle: 'Multi-line quoting, estimators & ATP order checkout', perms: ['QUOTE_ORDER'] },
    { id: 'orders', label: 'Order History', subtitle: 'Sales ledger & point-of-sale invoice lookup', perms: ['ORDER_HISTORY'] },
    { id: 'fulfillment', label: 'Fulfillment', subtitle: 'Open allocations, pick tickets & shipping', perms: ['FULFILLMENT'] },
    { id: 'catalog', label: 'Catalog & Kits', subtitle: 'Products, pricing, cycle counts & BOM rules', perms: ['CATALOG_VIEW'] },
    { id: 'purchasing', label: 'Purchasing', subtitle: 'Replenishment alerts, vendor POs & dock receiving', perms: ['PURCHASING', 'PURCHASING_VIEW'] },
    { id: 'warehouse', label: 'Warehouse Bins', subtitle: 'Facility locations, search & putaway slotting', perms: ['WAREHOUSE_MANAGE', 'CATALOG_VIEW'] },
    { id: 'auditing', label: 'Auditing', subtitle: 'Cycle count books, blind counts & stock ledger', perms: ['AUDITING'] },
    { id: 'customers', label: 'Customers & AR', subtitle: 'Accounts, credit limits & payment ledger', perms: ['CUSTOMER_VIEW'] },
    { id: 'users', label: 'Users & Roles', subtitle: 'Admin operator accounts & RBAC governance', perms: ['USER_MANAGE'] },
  ];

  // --- Helpers ---
  const $ = (sel, root = document) => root.querySelector(sel);
  const esc = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const money = (v) => `$${Number(v || 0).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
  const num = (v) => Number(v || 0).toLocaleString('en-US');

  function hasPerm(perm) {
    if (!state.user) return false;
    return state.user.role === 'ADMIN' || state.permissions.includes('*') || state.permissions.includes(perm);
  }
  function hasAnyPerm(perms) { return perms.some(hasPerm); }

  function toast(msg, type = 'success') {
    const el = document.createElement('div');
    el.className = `toast toast-${type}`;
    el.textContent = msg;
    $('#toast-container').appendChild(el);
    setTimeout(() => el.remove(), 3800);
  }

  function openModal(title, html) {
    $('#modal-title').textContent = title;
    $('#modal-body').innerHTML = html;
    $('#modal-overlay').classList.remove('hidden');
  }
  function closeModal() { $('#modal-overlay').classList.add('hidden'); }
  $('#modal-close').onclick = closeModal;
  $('#modal-overlay').addEventListener('click', (e) => { if (e.target.id === 'modal-overlay') closeModal(); });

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
    };
    return `<span class="badge ${map[up] || 'badge-slate'}">${esc(s)}</span>`;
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
        <span class="nav-dot"></span><span>${esc(n.label)}</span>
      </button>`).join('');
    $('#sidebar-nav').querySelectorAll('.nav-item').forEach((btn) => {
      btn.onclick = () => navigate(btn.dataset.view);
    });
    if (!state.activeView || !allowed.some((n) => n.id === state.activeView)) {
      state.activeView = allowed[0]?.id || 'catalog';
    }
  }

  async function enterApp(userData, perms) {
    state.user = userData;
    state.permissions = perms || [];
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
    $('#view-title').textContent = def.label;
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
    const barW = Math.max(8, Math.min(26, groupW * 0.34));
    const bars = rows.map((r, i) => {
      const x = padL + i * groupW + groupW / 2;
      const revH = (r.revenue / maxVal) * plotH;
      const profH = Math.max(0, (r.gross_profit / maxVal) * plotH);
      return `
        <rect x="${x - barW - 2}" y="${padT + plotH - revH}" width="${barW}" height="${revH}" rx="3" fill="#2563eb">
          <title>${esc(r.month)} Revenue: ${money(r.revenue)}</title>
        </rect>
        <rect x="${x + 2}" y="${padT + plotH - profH}" width="${barW}" height="${profH}" rx="3" fill="#059669">
          <title>${esc(r.month)} Profit: ${money(r.gross_profit)}</title>
        </rect>
        <text x="${x}" y="${h - 12}" text-anchor="middle" font-size="10" fill="#64748b">${esc(r.month)}</text>`;
    }).join('');
    return `
      <svg class="svg-chart" viewBox="0 0 ${w} ${h}">
        <line x1="${padL}" y1="${padT}" x2="${padL}" y2="${padT + plotH}" stroke="#cbd5e1" />
        <line x1="${padL}" y1="${padT + plotH}" x2="${w - padR}" y2="${padT + plotH}" stroke="#cbd5e1" />
        <text x="${padL - 6}" y="${padT + 8}" text-anchor="end" font-size="10" fill="#64748b">${money(maxVal).replace('.00', '')}</text>
        <text x="${padL - 6}" y="${padT + plotH}" text-anchor="end" font-size="10" fill="#64748b">$0</text>
        ${bars}
      </svg>
      <div class="flex sm muted mt-1">
        <span><span style="display:inline-block;width:10px;height:10px;background:#2563eb;border-radius:2px;margin-right:4px;"></span>Revenue</span>
        <span><span style="display:inline-block;width:10px;height:10px;background:#059669;border-radius:2px;margin-right:4px;"></span>Gross Profit</span>
      </div>`;
  }

  async function renderDashboard() {
    $('#topbar-actions').innerHTML = `
      <button class="btn btn-outline btn-sm" id="exp-kpis">Export KPIs CSV</button>
      <button class="btn btn-outline btn-sm" id="exp-cat">Export Margins CSV</button>`;
    $('#exp-kpis').onclick = () => downloadCsv('executive_kpis', 'executive_kpis.csv');
    $('#exp-cat').onclick = () => downloadCsv('margin_category', 'margin_by_category.csv');

    const [kpis, trend, catMargins, inv] = await Promise.all([
      api('/api/analytics/executive'),
      api('/api/analytics/monthly-trend'),
      api('/api/analytics/margins/category'),
      api('/api/analytics/valuation?top_n=5'),
    ]);
    const maxCatRev = Math.max(1, ...catMargins.map((c) => c.revenue));

    $('#view-content').innerHTML = `
      <div class="kpi-grid">
        <div class="kpi-card">
          <div class="kpi-label">Total Revenue</div>
          <div class="kpi-value">${money(kpis.total_revenue)}</div>
          <div class="kpi-sub">${kpis.total_orders} orders &middot; AOV ${money(kpis.average_order_value)}</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">Gross Profit</div>
          <div class="kpi-value">${money(kpis.gross_profit)}</div>
          <div class="kpi-sub">${kpis.gross_margin_pct.toFixed(1)}% margin on landed COGS</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">Inventory Asset Value</div>
          <div class="kpi-value">${money(kpis.inventory_asset_value)}</div>
          <div class="kpi-sub">${num(kpis.total_units_on_hand)} units &middot; ${kpis.low_stock_skus} low stock</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">Order Fill Rate</div>
          <div class="kpi-value">${kpis.order_fill_rate_pct.toFixed(1)}%</div>
          <div class="kpi-sub">${kpis.ready_to_ship_orders} ready &middot; ${kpis.awaiting_stock_orders} awaiting stock</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">Accounts Receivable</div>
          <div class="kpi-value">${money(kpis.total_receivables)}</div>
          <div class="kpi-sub">${kpis.credit_utilization_pct.toFixed(1)}% of ${money(kpis.total_credit_extended)} limit</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">Cycle Count Accuracy</div>
          <div class="kpi-value">${kpis.cycle_count_accuracy_pct.toFixed(1)}%</div>
          <div class="kpi-sub">Net variance: ${money(kpis.net_audit_variance_dollars)}</div>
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
              ${inv.backorder_exposure.map((b) => `<tr><td>${statusBadge('BACKORDERED')}</td><td>#${b.product_id}</td><td>${esc(b.product_name)}</td><td class="text-right">Deficit ${b.deficit} (ETA ${esc(b.restock_date || 'TBD')})</td></tr>`).join('')}
              ${inv.dead_stock.slice(0, 5).map((d) => `<tr><td><span class="badge badge-slate">DEAD STOCK</span></td><td>#${d.product_id}</td><td>${esc(d.product_name)}</td><td class="text-right">${d.on_hand} on hand (${money(d.landed_value)})</td></tr>`).join('')}
              ${!inv.backorder_exposure.length && !inv.dead_stock.length ? '<tr><td colspan="4" class="muted">No alerts.</td></tr>' : ''}
            </tbody>
          </table></div>
        </div>
      </div>`;
  }

  // --- 2. QUOTE & CART BUILDER ---
  const ESTIMATOR_FIELDS = {
    siding: [
      ['windows', 'Windows', 'number'], ['doors', 'Doors', 'number'],
      ['foundation_ft', 'Foundation Linear Ft', 'number'], ['gable_width', 'Gable Base Width (ft)', 'number'],
      ['outside_corners', 'Outside Corners', 'number'], ['inside_corners', 'Inside Corners', 'number'],
      ['total_wall_sqft', 'Total Wall Sq Ft', 'number'],
    ],
    roofing: [
      ['ridges_ft', 'Ridges (ft)', 'number'], ['eaves_ft', 'Eaves (ft)', 'number'],
      ['rakes_ft', 'Rakes (ft)', 'number'], ['valleys_ft', 'Valleys (ft)', 'number'],
      ['total_sqft', 'Roof Deck Sq Ft', 'number'],
    ],
    sheetrock: [['total_sqft', 'Total Sq Ft', 'number']],
    insulation: [['total_sqft', 'Total Sq Ft', 'number']],
  };

  async function renderQuotes() {
    const [products, custList] = await Promise.all([
      api('/api/catalog/products'),
      api('/api/customers'),
    ]);
    const heroes = products.filter((p) => p.sub_category_name === 'Hero');

    $('#view-content').innerHTML = `
      <div class="grid-cart">
        <div>
          <div class="card">
            <h3 class="card-title mb-1">Add Standalone SKU</h3>
            <div class="form-row">
              <div class="form-group">
                <label>Product</label>
                <select id="q-solo-sku">${products.map((p) => `<option value="${p.product_id}">#${p.product_id} ${esc(p.product_name)} (${esc(p.sub_type)}) — ${money(p.unit_price)}</option>`).join('')}</select>
              </div>
              <div class="form-group" style="max-width:130px;">
                <label>Quantity</label>
                <input id="q-solo-qty" type="number" min="1" step="any" value="1" />
              </div>
            </div>
            <button id="q-add-solo" class="btn btn-outline">Add Line to Cart</button>
          </div>

          <div class="card">
            <h3 class="card-title mb-1">Add Estimated Job Package (Kit / Site Estimator)</h3>
            <div class="form-row">
              <div class="form-group">
                <label>Main / Hero Product</label>
                <select id="q-pkg-sku">${(heroes.length ? heroes : products).map((p) => `<option value="${p.product_id}" data-cat="${esc(p.category_name)}">#${p.product_id} ${esc(p.brand_name)} ${esc(p.product_name)} (${esc(p.sub_type)})</option>`).join('')}</select>
              </div>
              <div class="form-group" style="max-width:180px;">
                <label>Mode</label>
                <select id="q-pkg-mode">
                  <option value="1">1 — Standard BOM Kit</option>
                  <option value="2">2 — Site-Specific Estimator</option>
                  <option value="4">4 — Main Item Only</option>
                </select>
              </div>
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
            <label>Customer Account</label>
            <select id="q-customer">
              <option value="">Guest Checkout (Account #0)</option>
              ${custList.map((c) => `<option value="${c.account_number}">#${c.account_number} ${esc(c.customer_name)} (Avail Credit: ${money(c.available_credit)})</option>`).join('')}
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

    async function refreshPkgExtra() {
      const sel = $('#q-pkg-sku');
      const pid = sel.value;
      const mode = $('#q-pkg-mode').value;
      const optCat = (sel.selectedOptions[0]?.dataset.cat || '').toLowerCase();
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
          $('#q-pkg-extra').innerHTML = `<div class="alert alert-warning">No site estimator registered for category '${esc(optCat)}'. Use Mode 1 or 4.</div>`;
        } else {
          $('#q-pkg-extra').innerHTML = `${colorHtml}<div class="form-row">${fields.map(([k, lbl]) => `
            <div class="form-group"><label>${esc(lbl)}</label><input type="number" min="0" step="any" data-spec="${k}" value="0" /></div>`).join('')}</div>`;
        }
      } else {
        $('#q-pkg-extra').innerHTML = `${colorHtml}<div class="form-group" style="max-width:160px;"><label>Main Item Quantity</label><input id="q-pkg-qty" type="number" min="1" step="any" value="10" /></div>`;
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

    $('#q-pkg-sku').onchange = refreshPkgExtra;
    $('#q-pkg-mode').onchange = refreshPkgExtra;
    $('#q-clear-cart').onclick = () => { state.cart = []; renderCart(); };
    $('#q-add-solo').onclick = () => {
      const pid = Number($('#q-solo-sku').value);
      const qty = Number($('#q-solo-qty').value);
      const prod = products.find((p) => p.product_id === pid);
      if (!prod || qty <= 0) return toast('Enter a valid positive quantity.', 'error');
      addLineToLocalCart({ id: prod.product_id, name: prod.product_name, sub_type: prod.sub_type, unit: prod.unit, price: prod.unit_price, quantity: qty, package_label: 'Standalone' });
      renderCart();
      toast(`Added ${prod.product_name} to cart.`);
    };
    $('#q-add-pkg').onclick = async () => {
      const pid = Number($('#q-pkg-sku').value);
      const mode = Number($('#q-pkg-mode').value);
      const color = $('#q-pkg-color')?.value || null;
      const body = { product_id: pid, mode, accessory_sub_type: color };
      if (mode === '2') {
        const specs = {};
        $('#q-pkg-extra').querySelectorAll('[data-spec]').forEach((el) => { specs[el.dataset.spec] = Number(el.value || 0); });
        body.site_specs = specs;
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
      const acctVal = $('#q-customer').value;
      const res = await api('/api/orders', {
        method: 'POST',
        body: JSON.stringify({
          items: state.cart.map((l) => ({ product_id: l.product_id, quantity: l.quantity, package_label: l.package_label })),
          account_number: acctVal ? Number(acctVal) : null,
          allow_push_date: allowPush,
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
    const rows = await api('/api/orders');
    $('#view-content').innerHTML = `
      <div class="card">
        <div class="card-header"><h3 class="card-title">Sales Ledger (${rows.length})</h3></div>
        <div class="table-wrap"><table>
          <thead><tr><th>INV #</th><th>Date</th><th>Status</th><th>Customer</th><th class="text-right">Total</th><th></th></tr></thead>
          <tbody>${rows.length ? rows.map((r) => `
            <tr>
              <td><strong>#${r.invoice_number}</strong></td>
              <td>${esc(r.date)}</td>
              <td>${statusBadge(r.status)}</td>
              <td>${esc(r.customer)}</td>
              <td class="text-right">${money(r.order_total)}</td>
              <td class="text-right"><button class="btn btn-outline btn-sm" data-inv="${r.invoice_number}">View</button></td>
            </tr>`).join('') : '<tr><td colspan="6" class="muted">No orders recorded yet.</td></tr>'}</tbody>
        </table></div>
      </div>`;
    $('#view-content').querySelectorAll('[data-inv]').forEach((b) => {
      b.onclick = () => showInvoiceModal(b.dataset.inv);
    });
  }

  // --- 4. FULFILLMENT ---
  async function renderFulfillment() {
    const rows = await api('/api/fulfillment/open');
    $('#view-content').innerHTML = `
      <div class="card">
        <div class="card-header"><h3 class="card-title">Open Allocated Orders (${rows.length})</h3></div>
        <div class="table-wrap"><table>
          <thead><tr><th>INV #</th><th>Target Date</th><th>Customer</th><th class="text-right">Items</th><th class="text-right">Total</th><th>Readiness</th><th>Actions</th></tr></thead>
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
          <div class="mb-2 sm muted">Customer: <strong>${esc(data.header.customer_name)}</strong> | Target Date: ${esc(data.header.order_date)}</div>
          <table>
            <thead><tr><th>Bin Barcode</th><th>SKU</th><th>Item</th><th class="text-right">Pick Qty</th><th>Check</th></tr></thead>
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
    $('#topbar-actions').innerHTML = canEdit ? `<button class="btn btn-primary btn-sm" id="cat-add-btn">+ New Product</button>` : '';

    const tabsHtml = `
      <div class="tabs">
        <button class="tab-btn ${state.catalogTab === 'products' ? 'active' : ''}" data-tab="products">Products</button>
        <button class="tab-btn ${state.catalogTab === 'kits' ? 'active' : ''}" data-tab="kits">Kit / BOM Rules</button>
      </div>`;

    if (state.catalogTab === 'kits') {
      const data = await api('/api/catalog/kit-rules');
      $('#view-content').innerHTML = `${tabsHtml}
        <div class="grid-2">
          <div class="card">
            <div class="card-header"><h3 class="card-title">Accessory BOM Ratios</h3></div>
            <div class="table-wrap"><table>
              <thead><tr><th>Category</th><th>Required Accessory</th><th class="text-right">Multiplier</th>${canEdit ? '<th></th>' : ''}</tr></thead>
              <tbody>${data.kit_rules.map((r) => `
                <tr><td>${esc(r.category)}</td><td>${esc(r.required_accessory)}</td><td class="text-right">${Number(r.quantity_multiplier).toFixed(2)}</td>
                ${canEdit ? `<td><button class="btn btn-outline btn-sm" data-delkit="${esc(r.category)}||${esc(r.required_accessory)}">Delete</button></td>` : ''}</tr>`).join('') || '<tr><td colspan="4" class="muted">No rules configured.</td></tr>'}</tbody>
            </table></div>
          </div>
          <div class="card">
            <h3 class="card-title mb-1">Matching Policies &amp; Estimators</h3>
            <table>
              <thead><tr><th>Category</th><th>Policy</th><th>Site Estimator</th></tr></thead>
              <tbody>${Object.entries(data.matching_rules).map(([cat, pol]) => `
                <tr><td>${esc(cat)}</td><td>${statusBadge(pol)}</td><td>${data.estimators.includes(cat) ? statusBadge('ACTIVE') : '<span class="muted">BOM/Custom</span>'}</td></tr>`).join('')}</tbody>
            </table>
            ${canEdit ? `
              <hr style="border:none;border-top:1px solid var(--border);margin:16px 0;" />
              <form id="kit-form" class="form-row">
                <input name="category" placeholder="Category" required />
                <input name="required_accessory" placeholder="Accessory" required />
                <input name="quantity_multiplier" type="number" step="0.01" min="0.01" placeholder="Mult" required />
                <button class="btn btn-primary btn-sm" type="submit">Save Rule</button>
              </form>` : ''}
          </div>
        </div>`;
      if (canEdit) {
        $('#kit-form').onsubmit = async (e) => {
          e.preventDefault();
          const fd = new FormData(e.target);
          try {
            await api('/api/catalog/kit-rules', { method: 'POST', body: JSON.stringify({ category: fd.get('category'), required_accessory: fd.get('required_accessory'), quantity_multiplier: Number(fd.get('quantity_multiplier')) }) });
            toast('Kit rule saved.'); renderCatalog();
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
      $('#view-content').innerHTML = `${tabsHtml}
        <div class="card">
          <div class="flex-between mb-2">
            <input id="cat-search" type="search" placeholder="Search SKU, name, brand, category..." style="max-width:320px;" />
            <span class="muted sm">${products.length} SKU(s)</span>
          </div>
          <div class="table-wrap"><table id="cat-table">
            <thead><tr><th>SKU</th><th>Category</th><th>Brand</th><th>Product</th><th class="text-right">Price</th><th class="text-right">Landed Cost</th><th class="text-right">OnHand / Avail / Incom</th>${canEdit ? '<th>Actions</th>' : ''}</tr></thead>
            <tbody></tbody>
          </table></div>
        </div>`;

      const paint = (q = '') => {
        const ql = q.toLowerCase();
        const filtered = products.filter((p) => !ql || `${p.product_id} ${p.product_name} ${p.sub_type} ${p.brand_name} ${p.category_name}`.toLowerCase().includes(ql));
        $('#cat-table tbody').innerHTML = filtered.map((p) => `
          <tr>
            <td><strong>#${p.product_id}</strong></td>
            <td>${esc(p.category_name)}</td>
            <td>${esc(p.brand_name)}</td>
            <td>${esc(p.product_name)} <span class="muted sm">(${esc(p.sub_type)})</span></td>
            <td class="text-right">${money(p.unit_price)}</td>
            <td class="text-right">${money(p.landed_cost)}</td>
            <td class="text-right">${p.quantity_on_hand} / <strong>${p.available}</strong> / ${p.quantity_incoming}</td>
            ${canEdit ? `<td class="flex">
              <button class="btn btn-outline btn-sm" data-price="${p.product_id}">Price</button>
              <button class="btn btn-outline btn-sm" data-cc="${p.product_id}">Count</button>
              <button class="btn btn-danger btn-sm" data-del="${p.product_id}">&times;</button>
            </td>` : ''}
          </tr>`).join('');
        if (canEdit) {
          $('#cat-table').querySelectorAll('[data-price]').forEach((b) => {
            const p = products.find((x) => x.product_id == b.dataset.price);
            b.onclick = () => {
              openModal(`Pricing — #${p.product_id} ${p.product_name}`, `
                <form id="price-form">
                  <div class="form-row">
                    <div class="form-group"><label>Unit Price ($)</label><input name="unit_price" type="number" step="0.01" min="0" value="${p.unit_price}" required /></div>
                    <div class="form-group"><label>Base Cost ($)</label><input name="base_cost" type="number" step="0.01" min="0" value="${p.base_cost}" required /></div>
                  </div>
                  <button class="btn btn-primary" type="submit">Update Pricing</button>
                </form>`);
              $('#price-form').onsubmit = async (e) => {
                e.preventDefault();
                const fd = new FormData(e.target);
                try {
                  await api(`/api/catalog/products/${p.product_id}/pricing`, { method: 'PATCH', body: JSON.stringify({ unit_price: Number(fd.get('unit_price')), base_cost: Number(fd.get('base_cost')) }) });
                  closeModal(); toast('Pricing updated.'); renderCatalog();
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
                  <div class="form-group"><label>Notes</label><input name="notes" placeholder="Reason / note" /></div>
                  <button class="btn btn-primary" type="submit">Save Count</button>
                </form>`);
              $('#cc-form').onsubmit = async (e) => {
                e.preventDefault();
                const fd = new FormData(e.target);
                try {
                  const res = await api(`/api/logistics/cycle-count/${p.product_id}`, { method: 'POST', body: JSON.stringify({ new_stock: Number(fd.get('new_stock')), notes: fd.get('notes') }) });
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
        }
      };
      paint();
      $('#cat-search').oninput = (e) => paint(e.target.value);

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
            try {
              const res = await api('/api/catalog/products', { method: 'POST', body: JSON.stringify(Object.fromEntries([...fd.entries()].map(([k, v]) => [k, ['product_name','sub_type','unit'].includes(k) ? v : Number(v)]))) });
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

  // --- 6. PURCHASING ---
  async function renderPurchasing() {
    const canEdit = hasPerm('PURCHASING');
    $('#topbar-actions').innerHTML = canEdit ? `<button class="btn btn-primary btn-sm" id="po-auto-btn">Auto-Generate POs</button>` : '';
    const tabsHtml = `
      <div class="tabs">
        <button class="tab-btn ${state.purchasingTab === 'low-stock' ? 'active' : ''}" data-ptab="low-stock">Low-Stock Replenishment</button>
        <button class="tab-btn ${state.purchasingTab === 'active' ? 'active' : ''}" data-ptab="active">Active POs</button>
        <button class="tab-btn ${state.purchasingTab === 'all' ? 'active' : ''}" data-ptab="all">All POs</button>
      </div>`;

    if (state.purchasingTab === 'low-stock') {
      const items = await api('/api/purchasing/low-stock');
      $('#view-content').innerHTML = `${tabsHtml}
        <div class="card"><div class="table-wrap"><table>
          <thead><tr><th>SKU</th><th>Brand</th><th>Product</th><th class="text-right">Pos / ROP</th><th class="text-right">Suggest</th><th>Urgency</th></tr></thead>
          <tbody>${items.length ? items.map((i) => `
            <tr><td>#${i.product_id}</td><td>${esc(i.brand_name)}</td><td>${esc(i.product_name)} (${esc(i.sub_type)})</td>
            <td class="text-right">${i.inventory_position} / ${i.reorder_point}</td><td class="text-right"><strong>${i.suggested_order_qty}</strong></td><td>${statusBadge(i.urgency)}</td></tr>`).join('')
            : '<tr><td colspan="6" class="muted">All SKUs are above their reorder points.</td></tr>'}</tbody>
        </table></div></div>`;
    } else {
      const filter = state.purchasingTab === 'active' ? 'ACTIVE' : 'ALL';
      const pos = await api(`/api/purchasing/pos?status_filter=${filter}`);
      $('#view-content').innerHTML = `${tabsHtml}
        <div class="card"><div class="table-wrap"><table>
          <thead><tr><th>PO #</th><th>Brand</th><th>Status</th><th>ETA</th><th class="text-right">Rec / Ord</th><th class="text-right">Merch Total</th>${canEdit ? '<th>Actions</th>' : ''}</tr></thead>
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
    if (canEdit && $('#po-auto-btn')) {
      $('#po-auto-btn').onclick = async () => {
        try {
          const res = await api('/api/purchasing/auto-replenish', { method: 'POST', body: JSON.stringify({ lead_days: 14 }) });
          toast(res.message); state.purchasingTab = 'active'; renderPurchasing();
        } catch (e) { toast(e.message, 'error'); }
      };
    }
  }

  // --- 7. WAREHOUSE BINS ---
  async function renderWarehouse() {
    const canEdit = hasPerm('WAREHOUSE_MANAGE');
    $('#topbar-actions').innerHTML = canEdit ? `<button class="btn btn-primary btn-sm" id="wh-add-bin">+ New Bin</button>` : '';
    const rows = await api(`/api/warehouse/locations?filter_mode=${state.warehouseFilter}`);
    $('#view-content').innerHTML = `
      <div class="tabs">
        ${[['all','All Bins'],['occupied','Occupied'],['empty_pick','Empty Pick'],['empty_storage','Empty Storage']].map(([k, lbl]) => `
          <button class="tab-btn ${state.warehouseFilter === k ? 'active' : ''}" data-wf="${k}">${lbl}</button>`).join('')}
      </div>
      <div class="card"><div class="table-wrap"><table>
        <thead><tr><th>Barcode</th><th>Type</th><th>Zone</th><th class="text-right">Pallets</th><th>Details</th>${canEdit ? '<th></th>' : ''}</tr></thead>
        <tbody>${rows.length ? rows.slice(0, 100).map((r) => `
          <tr>
            <td><code>${esc(r.barcode)}</code></td>
            <td>${esc(r.location_type)}</td>
            <td>${esc(r.room)}</td>
            <td class="text-right">${r.pallet_capacity}</td>
            <td>${r.product_name ? `${esc(r.product_name)} (${r.is_primary_pick ? 'PRIMARY' : 'OVERSTOCK'}, max ${r.max_unit_capacity})` : `${r.assigned_count || 0} item(s)`}</td>
            ${canEdit ? `<td><button class="btn btn-danger btn-sm" data-delbin="${esc(r.barcode)}">&times;</button></td>` : ''}
          </tr>`).join('') : '<tr><td colspan="6" class="muted">No matching bins found.</td></tr>'}</tbody>
      </table></div></div>`;
    $('#view-content').querySelectorAll('[data-wf]').forEach((b) => {
      b.onclick = () => { state.warehouseFilter = b.dataset.wf; renderWarehouse(); };
    });
    if (canEdit) {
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
      $('#view-content').querySelectorAll('[data-delbin]').forEach((b) => {
        b.onclick = async () => {
          if (!confirm(`Delete bin ${b.dataset.delbin}?`)) return;
          try { await api(`/api/warehouse/locations/${encodeURIComponent(b.dataset.delbin)}`, { method: 'DELETE' }); toast('Bin deleted.'); renderWarehouse(); }
          catch (err) { toast(err.message, 'error'); }
        };
      });
    }
  }

  // --- 8. AUDITING ---
  async function renderAuditing() {
    $('#topbar-actions').innerHTML = `<button class="btn btn-primary btn-sm" id="au-new-book">+ Generate Book</button>`;
    const summary = await api('/api/auditing/summary');
    const summaryHtml = `
      <div class="kpi-grid">
        <div class="kpi-card"><div class="kpi-label">Books</div><div class="kpi-value">${summary.open_books} / ${summary.completed_books}</div><div class="kpi-sub">Open / Completed</div></div>
        <div class="kpi-card"><div class="kpi-label">Accuracy</div><div class="kpi-value">${summary.accuracy_pct.toFixed(1)}%</div><div class="kpi-sub">${summary.exact_matches}/${summary.total_counted} exact matches</div></div>
        <div class="kpi-card"><div class="kpi-label">Net Variance</div><div class="kpi-value">${money(summary.net_variance_dollars)}</div><div class="kpi-sub">Surplus +${summary.surplus_units} | Shrink -${summary.shrinkage_units}</div></div>
      </div>
      <div class="tabs">
        <button class="tab-btn ${state.auditTab === 'books' ? 'active' : ''}" data-atab="books">Cycle Count Books</button>
        <button class="tab-btn ${state.auditTab === 'ledger' ? 'active' : ''}" data-atab="ledger">Transaction Ledger</button>
      </div>`;

    if (state.auditTab === 'books') {
      const books = await api('/api/auditing/books?status_filter=ALL');
      $('#view-content').innerHTML = `${summaryHtml}
        <div class="card"><div class="table-wrap"><table>
          <thead><tr><th>Book #</th><th>Title</th><th>Strategy</th><th>Mode</th><th>Progress</th><th>Status</th><th>Actions</th></tr></thead>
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
                <thead><tr><th>Bin</th><th>SKU</th><th>Product</th><th class="text-right">Expected</th><th class="text-right">Count</th></tr></thead>
                <tbody>${data.lines.map((l) => `
                  <tr>
                    <td><code>${esc(l.bin_barcode || '[UNSLOTTED]')}</code></td>
                    <td>#${l.product_id}</td>
                    <td>${esc(l.product_name)}</td>
                    <td class="text-right">${l.counted_qty !== null ? l.expected_qty : (blind ? '<span class="badge badge-indigo">BLIND</span>' : l.live_on_hand)}</td>
                    <td class="text-right">${l.counted_qty !== null ? l.counted_qty : (isOpen ? `<input type="number" min="0" data-cpid="${l.product_id}" placeholder="Count" style="max-width:90px;" />` : '-')}</td>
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
    } else {
      const txns = await api('/api/auditing/transactions?limit=100');
      $('#view-content').innerHTML = `${summaryHtml}
        <div class="card"><div class="table-wrap"><table>
          <thead><tr><th>Timestamp</th><th>Type</th><th>SKU</th><th>Product</th><th class="text-right">Delta</th><th>Ref</th><th>By</th></tr></thead>
          <tbody>${txns.length ? txns.map((t) => `
            <tr><td class="sm">${esc(t.created_at)}</td><td><span class="badge badge-slate">${esc(t.transaction_type)}</span></td><td>#${t.product_id}</td>
            <td>${esc(t.product_name)}</td><td class="text-right"><strong>${t.quantity_delta >= 0 ? '+' : ''}${t.quantity_delta}</strong></td>
            <td>${esc(t.reference_id || '-')}</td><td>${esc(t.performed_by)}</td></tr>`).join('') : '<tr><td colspan="7" class="muted">No ledger entries yet.</td></tr>'}</tbody>
        </table></div></div>`;
    }

    $('#view-content').querySelectorAll('[data-atab]').forEach((b) => {
      b.onclick = () => { state.auditTab = b.dataset.atab; renderAuditing(); };
    });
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

  // --- 9. CUSTOMERS & AR ---
  async function renderCustomers() {
    const canAdd = hasPerm('CUSTOMER_MANAGE');
    const canFin = hasPerm('FINANCE_MANAGE');
    $('#topbar-actions').innerHTML = canAdd ? `<button class="btn btn-primary btn-sm" id="cust-add-btn">+ New Customer</button>` : '';
    const rows = await api('/api/customers');
    $('#view-content').innerHTML = `
      <div class="card"><div class="table-wrap"><table>
        <thead><tr><th>Acct #</th><th>Customer</th><th class="text-right">Balance</th><th class="text-right">Limit</th><th>Utilization</th><th>Last Payment</th>${canFin ? '<th>Actions</th>' : ''}</tr></thead>
        <tbody>${rows.length ? rows.map((c) => {
          const pct = c.credit_limit > 0 ? Math.min(100, Math.round((c.unpaid_balance / c.credit_limit) * 100)) : 0;
          const color = pct >= 80 ? '#dc2626' : (pct >= 50 ? '#d97706' : '#059669');
          return `<tr>
            <td><strong>#${c.account_number}</strong></td><td>${esc(c.customer_name)}</td>
            <td class="text-right">${money(c.unpaid_balance)}</td><td class="text-right">${money(c.credit_limit)}</td>
            <td><div class="progress-track"><div class="progress-fill" style="width:${pct}%;background:${color};"></div></div><div class="sm muted">${pct}%</div></td>
            <td>${esc(c.last_payment_date || 'N/A')}</td>
            ${canFin ? `<td class="flex">
              <button class="btn btn-success btn-sm" data-pay="${c.account_number}">Pay</button>
              <button class="btn btn-outline btn-sm" data-lim="${c.account_number}">Limit</button>
            </td>` : ''}
          </tr>`;
        }).join('') : '<tr><td colspan="7" class="muted">No customers registered.</td></tr>'}</tbody>
      </table></div></div>`;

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
    if (canFin) {
      $('#view-content').querySelectorAll('[data-pay]').forEach((b) => {
        b.onclick = () => {
          openModal(`Record Payment — Acct #${b.dataset.pay}`, `
            <form id="pay-form">
              <div class="form-group"><label>Payment Amount ($)</label><input name="amount" type="number" step="0.01" min="0.01" required /></div>
              <button class="btn btn-success" type="submit">Apply Payment</button>
            </form>`);
          $('#pay-form').onsubmit = async (e) => {
            e.preventDefault();
            try {
              const res = await api(`/api/customers/${b.dataset.pay}/payments`, { method: 'POST', body: JSON.stringify({ payment_amount: Number(new FormData(e.target).get('amount')) }) });
              closeModal(); toast(res.message); renderCustomers();
            } catch (err) { toast(err.message, 'error'); }
          };
        };
      });
      $('#view-content').querySelectorAll('[data-lim]').forEach((b) => {
        b.onclick = () => {
          openModal(`Update Credit Limit — Acct #${b.dataset.lim}`, `
            <form id="lim-form">
              <div class="form-group"><label>New Credit Limit ($)</label><input name="limit" type="number" min="0" step="1" required /></div>
              <button class="btn btn-primary" type="submit">Update Limit</button>
            </form>`);
          $('#lim-form').onsubmit = async (e) => {
            e.preventDefault();
            try {
              const res = await api(`/api/customers/${b.dataset.lim}/credit-limit`, { method: 'PATCH', body: JSON.stringify({ credit_limit: Number(new FormData(e.target).get('limit')) }) });
              closeModal(); toast(res.message); renderCustomers();
            } catch (err) { toast(err.message, 'error'); }
          };
        };
      });
    }
  }

  // --- 10. USERS & ROLES (ADMIN) ---
  async function renderUsers() {
    $('#topbar-actions').innerHTML = `<button class="btn btn-primary btn-sm" id="usr-add-btn">+ New User</button>`;
    const data = await api('/api/users');
    $('#view-content').innerHTML = `
      <div class="card"><div class="table-wrap"><table>
        <thead><tr><th>ID</th><th>Username</th><th>Full Name</th><th>Role</th><th>Status</th><th>Actions</th></tr></thead>
        <tbody>${data.users.map((u) => `
          <tr>
            <td>${u.user_id}</td><td><strong>${esc(u.username)}</strong></td><td>${esc(u.full_name)}</td>
            <td><span class="badge badge-indigo">${esc(u.role)}</span></td>
            <td>${statusBadge(u.is_active ? 'ACTIVE' : 'INACTIVE')}</td>
            <td class="flex">
              <button class="btn btn-outline btn-sm" data-urole="${esc(u.username)}">Role</button>
              <button class="btn btn-outline btn-sm" data-upw="${esc(u.username)}">Password</button>
              <button class="btn ${u.is_active ? 'btn-danger' : 'btn-success'} btn-sm" data-uact="${esc(u.username)}" data-val="${u.is_active ? '0' : '1'}">${u.is_active ? 'Disable' : 'Enable'}</button>
            </td>
          </tr>`).join('')}</tbody>
      </table></div></div>`;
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
    $('#view-content').querySelectorAll('[data-urole]').forEach((b) => {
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
    $('#view-content').querySelectorAll('[data-upw]').forEach((b) => {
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
    $('#view-content').querySelectorAll('[data-uact]').forEach((b) => {
      b.onclick = async () => {
        try {
          await api(`/api/users/${encodeURIComponent(b.dataset.uact)}/active`, { method: 'PATCH', body: JSON.stringify({ is_active: b.dataset.val === '1' }) });
          toast('Status updated.'); renderUsers();
        } catch (err) { toast(err.message, 'error'); }
      };
    });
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
