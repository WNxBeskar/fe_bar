/* Supply chain hub UI (classic script, loaded before Alpine). Registers the `hub` Alpine component.
   Contract: hub/API.md. Approvals are only ever triggered by an explicit click in a confirmation modal. */
(function () {
  "use strict";

  const f = () => window.fmt;
  const MODES = ["Road", "Sea", "Air", "Courier"];
  const STATUSES = ["Proposed", "Approved", "In Transit", "Received", "Rejected", "Cancelled"];
  const SUGGESTIONS = [
    "Which SKUs are most likely to stock out in the next 4 weeks?",
    "Propose the best stock move to protect Nottingham",
    "What is our E&O exposure by DC?",
    "How would the US 25% tariff scenario change move costs into Memphis?",
  ];

  function n(v) {
    const x = Number(v);
    return Number.isFinite(x) ? x : null;
  }

  /* Normalise economics from a recommendation, an evaluate response or a hub.inventory_movements row. */
  function econOf(o) {
    if (!o) return null;
    if (o.evaluation && !o.cost && o.est_total_cost_gbp === undefined) o = Object.assign({}, o, o.evaluation);
    const c = o.cost || {};
    const pick = (a, b) => (a !== undefined && a !== null ? n(a) : n(b));
    const total = pick(c.total, o.est_total_cost_gbp !== undefined ? o.est_total_cost_gbp : o.total_cost_gbp);
    const avoided = n(o.lost_sales_avoided_gbp);
    const created = n(o.lost_sales_created_gbp);
    if (total === null && avoided === null && created === null) return null;
    const net = n(o.net_benefit_gbp) !== null ? n(o.net_benefit_gbp) : (avoided || 0) - (created || 0) - (total || 0);
    const meets = o.meets_rule !== undefined ? o.meets_rule : (o.evaluation && o.evaluation.meets_rule !== undefined ? o.evaluation.meets_rule : null);
    return {
      meets_rule: meets,
      freight: pick(c.freight, o.est_freight_gbp),
      handling: pick(c.handling, o.est_handling_gbp),
      insurance: pick(c.insurance, o.est_insurance_gbp),
      net_duty: pick(c.net_duty, o.est_net_duty_gbp),
      fixed: pick(c.fixed, o.est_fixed_gbp),
      total, avoided, created, net,
    };
  }

  /* The hub's rule: never introduce lost sales unless what the move creates is less than what it avoids,
     and the move must pay for itself: created < avoided AND cost + created < avoided. */
  function ruleOk(e) {
    if (!e || e.avoided === null || e.total === null) return false;
    const created = e.created || 0;
    const ok = created < e.avoided && e.total + created < e.avoided;
    return e.meets_rule === false ? false : ok;  // the server's verdict, when given, must also pass
  }

  function ruleText(e) {
    if (!e) return "Economics unavailable - fill in the move to evaluate it.";
    if (e.avoided === null || e.total === null) return "Economics unavailable for this move.";
    const created = e.created || 0;
    if (!(created < e.avoided)) return "Moving this stock creates as much lost sales at the origin as it avoids at the destination.";
    if (!(e.total + created < e.avoided)) return "Move cost plus lost sales created at the origin is not less than the lost sales avoided.";
    if (e.meets_rule === false) return "The planning service reports this move fails the lost-sales rule.";
    return "Passes the rule: cost + lost sales created < lost sales avoided.";
  }

  function trapFocus(evt, root) {
    if (!root) return;
    const nodes = Array.from(root.querySelectorAll('button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'))
      .filter((el) => el.offsetParent !== null);
    if (!nodes.length) return;
    const first = nodes[0];
    const last = nodes[nodes.length - 1];
    if (evt.shiftKey && document.activeElement === first) { last.focus(); evt.preventDefault(); }
    else if (!evt.shiftKey && document.activeElement === last) { first.focus(); evt.preventDefault(); }
  }

  function focusFirst(root) {
    if (!root) return;
    const el = root.querySelector("[autofocus]") || root.querySelector("input:not([disabled]), select, textarea, button");
    if (el) el.focus();
  }

  function emptyMoveForm(asOf, scenario) {
    return {
      sku: "", product_name: "", case_pack: 1, origin_dc_id: "", dest_dc_id: "", mode: "Road",
      units: null, ship_date: asOf ? f().addDays(asOf, 1) : "", scenario: scenario || "Baseline", notes: "",
    };
  }

  function emptyFoForm(asOf) {
    return {
      sku: "", product_name: "", case_pack: 1, dc_id: "", supplier_id: "", units: null, lead_time_days: null,
      order_date: asOf || "", promised_date: "", promisedManual: false, notes: "",
    };
  }

  function productPicker() {
    return { query: "", results: [], open: false, active: -1, timer: null, loading: false };
  }

  document.addEventListener("alpine:init", () => {
    window.Alpine.data("hub", () => ({
      fmt: window.fmt,
      MODES, STATUSES, SUGGESTIONS,
      page: "executive",
      pages: [
        { id: "executive", label: "Executive summary" },
        { id: "inventory", label: "Inventory" },
        { id: "moves", label: "Stock moves" },
        { id: "orders", label: "Factory orders" },
      ],
      theme: "light",
      scenario: "Baseline",
      meta: { as_of: "", horizon_days: 90, scenarios: ["Baseline"], dcs: [], modes: MODES, suppliers: [] },
      me: { email: "" },
      waking: false,
      toasts: [],
      loaded: {},

      exec: null, execLoading: false, execErr: "", trendMetric: "fill_rate",
      inv: { rows: [], loading: false, err: "", dc: "", q: "", risk: "", sortKey: "projected_lost_sales_gbp_90", sortDir: -1, timer: null },
      detail: { open: false, sku: "", dc: "", data: null, loading: false, err: "" },
      recs: { movements: [], factory_orders: [], loading: false, err: "", expanded: -1, creating: -1 },
      moves: { rows: [], loading: false, err: "", status: "" },
      fos: { rows: [], loading: false, err: "", status: "" },

      mv: { open: false, mode: "create", id: "", form: emptyMoveForm(), econ: null, evaluating: false, evalErr: "", saving: false, timer: null, picker: productPicker() },
      fo: { open: false, mode: "create", id: "", form: emptyFoForm(), saving: false, saved: null, effect: null, effectLoading: false, picker: productPicker() },
      confirm: { open: false, kind: "movement", action: "approve", record: null, econ: null, busy: false },
      chat: { open: false, messages: [], input: "", busy: false },
      lastFocus: null,

      /* ---------- lifecycle ---------- */
      init() {
        const saved = localStorage.getItem("hub-theme");
        this.theme = saved || (window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
        document.documentElement.setAttribute("data-theme", this.theme);
        window.api.onSlow((v) => { this.waking = v; });
        const hash = (location.hash || "").replace("#", "");
        if (this.pages.some((p) => p.id === hash)) this.page = hash;
        window.addEventListener("hashchange", () => {
          const h = (location.hash || "").replace("#", "");
          if (h !== this.page && this.pages.some((p) => p.id === h)) this.go(h);
        });
        this.loadMe();
        this.loadMeta().then(() => this.loadPage(this.page));
      },

      async loadMe() {
        try { this.me = (await window.api.get("/me")) || {}; } catch (e) { this.me = { email: "" }; }
      },

      async loadMeta() {
        try {
          const m = (await window.api.get("/meta")) || {};
          this.meta = {
            as_of: m.as_of || "",
            horizon_days: m.horizon_days || 90,
            scenarios: (m.scenarios && m.scenarios.length) ? m.scenarios : ["Baseline"],
            dcs: (m.dcs && m.dcs.length) ? m.dcs : f().DC_ORDER.map((d) => ({ dc_id: d, dc_name: f().dcName(d) })),
            modes: (m.modes && m.modes.length) ? m.modes : MODES,
            suppliers: m.suppliers || [],
          };
          if (!this.meta.scenarios.includes(this.scenario)) this.scenario = this.meta.scenarios.includes("Baseline") ? "Baseline" : this.meta.scenarios[0];
        } catch (e) {
          this.meta.dcs = f().DC_ORDER.map((d) => ({ dc_id: d, dc_name: f().dcName(d) }));
          this.toast("error", "Could not load settings: " + e.message);
        }
      },

      title() {
        const p = this.pages.find((x) => x.id === this.page);
        return p ? p.label : "";
      },

      go(id) {
        this.page = id;
        if (location.hash !== "#" + id) history.replaceState(null, "", "#" + id);
        this.loadPage(id);
        this.$nextTick(() => window.charts.resizeAll());
      },

      loadPage(id, force) {
        if (this.loaded[id] && !force) return;
        this.loaded[id] = true;
        if (id === "executive") this.loadExecutive();
        if (id === "inventory") this.loadInventory();
        if (id === "moves") { this.loadRecs(); this.loadMoves(); }
        if (id === "orders") { this.loadFos(); this.loadRecs(); }
      },

      refreshPage() {
        this.loaded[this.page] = false;
        this.loadPage(this.page, true);
      },

      setScenario(s) {
        this.scenario = s;
        this.loaded.executive = false;
        this.recs.movements = [];
        this.recs.factory_orders = [];
        if (this.page === "executive") this.loadPage("executive", true);
        if (this.page === "moves" || this.page === "orders") this.loadRecs();
        if (this.mv.open) this.scheduleEvaluate();
      },

      toggleTheme() {
        this.theme = this.theme === "dark" ? "light" : "dark";
        document.documentElement.setAttribute("data-theme", this.theme);
        localStorage.setItem("hub-theme", this.theme);
        this.$nextTick(() => window.charts.redrawAll());
      },

      toast(kind, text) {
        const id = Date.now() + Math.random();
        this.toasts.push({ id, kind, text });
        setTimeout(() => { this.toasts = this.toasts.filter((t) => t.id !== id); }, kind === "error" ? 8000 : 4500);
      },

      /* after any write, refresh everything that depends on projections */
      afterWrite() {
        this.loaded = { [this.page]: true };
        if (this.page === "executive") this.loadExecutive();
        if (this.page === "inventory") this.loadInventory();
        if (this.page === "moves") { this.loadRecs(); this.loadMoves(); }
        if (this.page === "orders") { this.loadFos(); this.loadRecs(); }
        if (this.detail.open && this.detail.sku) this.loadDetail(this.detail.sku, this.detail.dc);
      },

      /* ---------- executive ---------- */
      async loadExecutive() {
        this.execLoading = true;
        this.execErr = "";
        try {
          this.exec = await window.api.get("/executive", { scenario: this.scenario });
          this.$nextTick(() => this.renderExecCharts());
        } catch (e) {
          this.execErr = e.message;
        } finally {
          this.execLoading = false;
        }
      },

      kpi(key) {
        return this.exec && this.exec.kpis ? this.exec.kpis[key] : null;
      },

      lostSalesDelta() {
        const a = n(this.kpi("projected_lost_sales_gbp_90"));
        const b = n(this.kpi("projected_lost_sales_gbp_90_with_proposals"));
        if (a === null || b === null) return null;
        return b - a;
      },

      renderExecCharts() {
        if (!this.exec) return;
        const g = (v) => f().gbp(v, true);
        const metric = this.trendMetric;
        window.charts.lineByDc("ch-fill", this.exec.fill_rate_weekly || [], "week", metric, (v) => f().pct(v, 0));
        window.charts.lineByDc("ch-position", this.exec.projected_position_by_dc || [], "date", "on_hand_value_gbp", g);
        window.charts.stackedByDc("ch-lost", this.exec.projected_lost_sales_weekly || [], "week", "lost_sales_gbp", g);
      },

      setTrend(m) {
        this.trendMetric = m;
        this.$nextTick(() => this.renderExecCharts());
      },

      riskByDc() {
        const rows = (this.exec && this.exec.risk_by_dc) || [];
        return f().DC_ORDER.map((d) => rows.find((r) => r.dc_id === d)).filter(Boolean)
          .concat(rows.filter((r) => !f().DC_ORDER.includes(r.dc_id)));
      },

      maxOf(rows, key) {
        return Math.max(1, ...(rows || []).map((r) => Number(r[key]) || 0));
      },

      pendingKind(p) {
        if (p.kind) return p.kind === "factory_order" ? "factory_order" : "movement";
        return p.order_id ? "factory_order" : "movement";
      },

      pendingSummary(p) {
        if (this.pendingKind(p) === "factory_order") {
          return f().num(p.units) + " × " + (p.product_name || p.sku) + " to " + f().dcName(p.dc_id);
        }
        return f().num(p.units) + " × " + (p.product_name || p.sku) + " " + f().dcName(p.origin_dc_id) + " → " + f().dcName(p.dest_dc_id) + " (" + (p.mode || "") + ")";
      },

      /* ---------- inventory ---------- */
      async loadInventory() {
        this.inv.loading = true;
        this.inv.err = "";
        try {
          this.inv.rows = window.api.asList(await window.api.get("/inventory", { dc: this.inv.dc, q: this.inv.q, risk: this.inv.risk }));
        } catch (e) {
          this.inv.err = e.message;
        } finally {
          this.inv.loading = false;
        }
      },

      invSearch() {
        clearTimeout(this.inv.timer);
        this.inv.timer = setTimeout(() => this.loadInventory(), 350);
      },

      invRows() {
        const q = (this.inv.q || "").toLowerCase();
        let rows = this.inv.rows.filter((r) => {
          if (this.inv.dc && r.dc_id !== this.inv.dc) return false;
          if (q && !((r.sku || "") + " " + (r.product_name || "")).toLowerCase().includes(q)) return false;
          if (this.inv.risk === "high" && !(Number(r.stockout_prob_d28) >= 0.5)) return false;
          if (this.inv.risk === "stockout" && !(Number(r.projected_lost_units_90) > 0)) return false;
          if (this.inv.risk === "excess" && !(Number(r.excess_value_gbp) > 0)) return false;
          return true;
        });
        const k = this.inv.sortKey;
        const dir = this.inv.sortDir;
        rows = rows.slice().sort((a, b) => {
          const x = a[k];
          const y = b[k];
          const nx = Number(x);
          const ny = Number(y);
          if (Number.isFinite(nx) && Number.isFinite(ny)) return (nx - ny) * dir;
          if (x === null || x === undefined) return 1;
          if (y === null || y === undefined) return -1;
          return String(x).localeCompare(String(y)) * dir;
        });
        return rows;
      },

      sortBy(key) {
        if (this.inv.sortKey === key) this.inv.sortDir = -this.inv.sortDir;
        else { this.inv.sortKey = key; this.inv.sortDir = -1; }
      },

      sortArrow(key) {
        if (this.inv.sortKey !== key) return "";
        return this.inv.sortDir > 0 ? "▲" : "▼";
      },

      ariaSort(key) {
        if (this.inv.sortKey !== key) return "none";
        return this.inv.sortDir > 0 ? "ascending" : "descending";
      },

      async openDetail(sku, dc) {
        this.lastFocus = document.activeElement;
        this.detail = { open: true, sku, dc: dc || "", data: null, loading: true, err: "" };
        this.$nextTick(() => focusFirst(this.$refs.detailDrawer));
        await this.loadDetail(sku, dc);
      },

      async loadDetail(sku, dc) {
        this.detail.loading = true;
        this.detail.err = "";
        try {
          const d = await window.api.get("/inventory/" + encodeURIComponent(sku));
          if (this.detail.sku !== sku) return;
          this.detail.data = d;
          this.detail.dc = dc || this.detail.dc;
          this.$nextTick(() => window.charts.projection("ch-detail", this.detailProjection()));
        } catch (e) {
          this.detail.err = e.message;
        } finally {
          this.detail.loading = false;
        }
      },

      closeDetail() {
        this.detail.open = false;
        window.charts.dispose("ch-detail");
        if (this.lastFocus) this.lastFocus.focus();
      },

      dget(...keys) {
        const d = this.detail.data || {};
        for (const k of keys) if (d[k] !== undefined) return d[k];
        return undefined;
      },

      detailPositions() { return window.api.asList(this.dget("positions", "inventory")); },
      detailProjection() { return window.api.asList(this.dget("projection", "projections")); },
      detailOpenPos() { return window.api.asList(this.dget("open_purchase_orders", "open_pos", "purchase_orders")); },
      detailOrders() { return window.api.asList(this.dget("factory_orders", "orders")); },
      detailMoves() { return window.api.asList(this.dget("movements", "inventory_movements")); },
      detailLanes() { return window.api.asList(this.dget("lane_costs", "lanes")); },
      detailProduct() {
        const p = this.dget("product");
        if (p) return p;
        const pos = this.detailPositions()[0] || {};
        return { sku: this.detail.sku, product_name: pos.product_name, case_pack: pos.case_pack, unit_cost_gbp: pos.unit_cost_gbp };
      },

      cols(rows, preferred) {
        if (!rows || !rows.length) return [];
        const keys = Object.keys(rows[0]);
        const first = (preferred || []).filter((k) => keys.includes(k));
        return first.concat(keys.filter((k) => !first.includes(k))).slice(0, 10);
      },

      label(k) {
        return String(k).replace(/_gbp$/, " £").replace(/_/g, " ");
      },

      proposeMoveFromDetail() {
        const prod = this.detailProduct();
        const positions = this.detailPositions();
        const dest = this.detail.dc || (positions.slice().sort((a, b) => Number(b.projected_lost_sales_gbp_90 || 0) - Number(a.projected_lost_sales_gbp_90 || 0))[0] || {}).dc_id || "";
        const donor = positions.filter((p) => p.dc_id !== dest).sort((a, b) => Number(b.on_hand || 0) - Number(a.on_hand || 0))[0];
        this.openMove({
          sku: this.detail.sku, product_name: prod.product_name, case_pack: prod.case_pack,
          dest_dc_id: dest, origin_dc_id: donor ? donor.dc_id : "",
        });
      },

      proposeFoFromDetail() {
        const prod = this.detailProduct();
        this.openFo({ sku: this.detail.sku, product_name: prod.product_name, case_pack: prod.case_pack, dc_id: this.detail.dc || "" });
      },

      /* ---------- recommendations ---------- */
      async loadRecs() {
        this.recs.loading = true;
        this.recs.err = "";
        try {
          const r = (await window.api.get("/recommendations", { scenario: this.scenario, limit: 50 })) || {};
          this.recs.movements = window.api.asList(r.movements);
          this.recs.factory_orders = window.api.asList(r.factory_orders);
        } catch (e) {
          this.recs.err = e.message;
        } finally {
          this.recs.loading = false;
        }
      },

      econ(o) { return econOf(o); },
      ruleOk(e) { return ruleOk(e); },
      ruleText(e) { return ruleText(e); },

      async createFromRec(rec, i) {
        this.recs.creating = i;
        try {
          const row = await window.api.post("/movements", {
            sku: rec.sku, origin_dc_id: rec.origin_dc_id, dest_dc_id: rec.dest_dc_id, mode: rec.mode,
            units: rec.units, ship_date: rec.ship_date, scenario: this.scenario, source: "Recommender",
            notes: rec.rationale || undefined,
          });
          this.toast("ok", "Proposal " + ((row && row.movement_id) || "") + " created - awaiting approval");
          this.afterWrite();
        } catch (e) {
          this.toast("error", e.message);
        } finally {
          this.recs.creating = -1;
        }
      },

      async createFoFromRec(rec, i) {
        this.recs.creating = 1000 + i;
        try {
          const row = await window.api.post("/factory-orders", {
            sku: rec.sku, dc_id: rec.dc_id, supplier_id: rec.supplier_id || undefined, units: rec.units,
            lead_time_days: rec.lead_time_days || undefined, source: "Recommender", notes: rec.rationale || undefined,
          });
          this.toast("ok", "Factory order " + ((row && row.order_id) || "") + " proposed - awaiting approval");
          this.afterWrite();
        } catch (e) {
          this.toast("error", e.message);
        } finally {
          this.recs.creating = -1;
        }
      },

      openRecInModal(rec) {
        if (this.page !== "moves") this.go("moves");
        this.openMove({
          sku: rec.sku, product_name: rec.product_name, origin_dc_id: rec.origin_dc_id, dest_dc_id: rec.dest_dc_id,
          mode: rec.mode, units: rec.units, ship_date: rec.ship_date,
        });
      },

      /* ---------- movements ---------- */
      async loadMoves() {
        this.moves.loading = true;
        this.moves.err = "";
        try {
          this.moves.rows = window.api.asList(await window.api.get("/movements", { status: this.moves.status }));
        } catch (e) {
          this.moves.err = e.message;
        } finally {
          this.moves.loading = false;
        }
      },

      setMoveStatus(s) {
        this.moves.status = s;
        this.loadMoves();
      },

      openMove(prefill, row) {
        this.lastFocus = document.activeElement;
        const form = Object.assign(emptyMoveForm(this.meta.as_of, this.scenario), prefill || {});
        if (row) {
          Object.assign(form, {
            sku: row.sku, product_name: row.product_name || "", origin_dc_id: row.origin_dc_id, dest_dc_id: row.dest_dc_id,
            mode: row.mode, units: Number(row.units), ship_date: String(row.ship_date || "").slice(0, 10),
            scenario: row.scenario || this.scenario, notes: row.notes || "",
          });
        }
        this.mv = {
          open: true, mode: row ? "edit" : "create", id: row ? row.movement_id : "", form,
          econ: row ? econOf(row) : null, evaluating: false, evalErr: "", saving: false, timer: null, picker: productPicker(),
        };
        this.mv.picker.query = form.sku ? form.sku + (form.product_name ? " - " + form.product_name : "") : "";
        if (form.sku && !form.case_pack) this.lookupCasePack(form);
        this.$nextTick(() => focusFirst(this.$refs.mvModal));
        this.scheduleEvaluate();
      },

      async lookupCasePack(form) {
        try {
          const res = window.api.asList(await window.api.get("/products", { q: form.sku }));
          const p = res.find((x) => x.sku === form.sku);
          if (p) { form.case_pack = p.case_pack || 1; if (!form.product_name) form.product_name = p.product_name; }
        } catch (e) { /* case pack is a convenience only */ }
      },

      mvReady() {
        const fm = this.mv.form;
        return fm.sku && fm.origin_dc_id && fm.dest_dc_id && fm.origin_dc_id !== fm.dest_dc_id && fm.mode && Number(fm.units) > 0;
      },

      scheduleEvaluate() {
        clearTimeout(this.mv.timer);
        if (!this.mv.open) return;
        if (!this.mvReady()) { this.mv.econ = null; this.mv.evalErr = ""; return; }
        this.mv.timer = setTimeout(() => this.evaluateMove(), 450);
      },

      async evaluateMove() {
        const fm = this.mv.form;
        if (!this.mvReady()) return;
        const key = JSON.stringify([fm.sku, fm.origin_dc_id, fm.dest_dc_id, fm.mode, fm.units, fm.ship_date, fm.scenario]);
        this.mv.evaluating = true;
        this.mv.evalErr = "";
        try {
          const r = await window.api.post("/movements/evaluate", {
            sku: fm.sku, origin_dc_id: fm.origin_dc_id, dest_dc_id: fm.dest_dc_id, mode: fm.mode,
            units: Number(fm.units), ship_date: fm.ship_date || undefined, scenario: fm.scenario || this.scenario,
          });
          const now = JSON.stringify([fm.sku, fm.origin_dc_id, fm.dest_dc_id, fm.mode, fm.units, fm.ship_date, fm.scenario]);
          if (now === key) { this.mv.econ = econOf(r); this.mv.evalResult = r; }
        } catch (e) {
          this.mv.econ = null;
          this.mv.evalErr = e.message;
        } finally {
          this.mv.evaluating = false;
        }
      },

      async saveMove() {
        if (!this.mvReady()) return;
        const fm = this.mv.form;
        this.mv.saving = true;
        try {
          if (this.mv.mode === "edit") {
            await window.api.patch("/movements/" + encodeURIComponent(this.mv.id), {
              units: Number(fm.units), mode: fm.mode, ship_date: fm.ship_date || undefined, scenario: fm.scenario || undefined,
              notes: fm.notes || null,
            });
            this.toast("ok", "Proposal " + this.mv.id + " updated");
          } else {
            const row = await window.api.post("/movements", {
              sku: fm.sku, origin_dc_id: fm.origin_dc_id, dest_dc_id: fm.dest_dc_id, mode: fm.mode, units: Number(fm.units),
              ship_date: fm.ship_date || undefined, scenario: fm.scenario || this.scenario, source: "User", notes: fm.notes || undefined,
            });
            this.toast("ok", "Proposal " + ((row && row.movement_id) || "") + " created - awaiting approval");
          }
          this.closeMove();
          this.afterWrite();
        } catch (e) {
          this.toast("error", e.message);
        } finally {
          this.mv.saving = false;
        }
      },

      closeMove() {
        clearTimeout(this.mv.timer);
        this.mv.open = false;
        if (this.lastFocus) this.lastFocus.focus();
      },

      moveActions(row) {
        switch (row.status) {
          case "Proposed": return ["edit", "approve", "reject", "delete"];
          case "Approved": return ["transit", "cancel"];
          case "In Transit": return ["received", "cancel"];
          default: return [];
        }
      },

      async moveAction(row, act) {
        const id = row.movement_id;
        if (act === "edit") return this.openMove(null, row);
        if (act === "approve" || act === "reject" || act === "cancel" || act === "delete") return this.openConfirm("movement", act, row);
        const status = act === "transit" ? "In Transit" : "Received";
        try {
          await window.api.patch("/movements/" + encodeURIComponent(id), { status });
          this.toast("ok", id + " marked " + status.toLowerCase());
          this.afterWrite();
        } catch (e) {
          this.toast("error", e.message);
        }
      },

      /* ---------- factory orders ---------- */
      async loadFos() {
        this.fos.loading = true;
        this.fos.err = "";
        try {
          this.fos.rows = window.api.asList(await window.api.get("/factory-orders", { status: this.fos.status }));
        } catch (e) {
          this.fos.err = e.message;
        } finally {
          this.fos.loading = false;
        }
      },

      setFoStatus(s) {
        this.fos.status = s;
        this.loadFos();
      },

      openFo(prefill, row) {
        this.lastFocus = document.activeElement;
        const form = Object.assign(emptyFoForm(this.meta.as_of), prefill || {});
        if (row) {
          Object.assign(form, {
            sku: row.sku, product_name: row.product_name || "", dc_id: row.dc_id, supplier_id: row.supplier_id || "",
            units: Number(row.units), lead_time_days: n(row.lead_time_days), order_date: String(row.order_date || "").slice(0, 10),
            promised_date: String(row.promised_date || "").slice(0, 10), promisedManual: true, notes: row.notes || "",
          });
        }
        this.fo = { open: true, mode: row ? "edit" : "create", id: row ? row.order_id : "", form, saving: false, saved: null, effect: null, effectLoading: false, picker: productPicker() };
        this.fo.picker.query = form.sku ? form.sku + (form.product_name ? " - " + form.product_name : "") : "";
        if (form.sku && (!form.case_pack || form.case_pack === 1)) this.lookupCasePack(form);
        this.syncPromised();
        this.$nextTick(() => focusFirst(this.$refs.foModal));
      },

      syncPromised() {
        const fm = this.fo.form;
        if (!fm.promisedManual && fm.order_date && Number(fm.lead_time_days) > 0) {
          fm.promised_date = f().addDays(fm.order_date, Number(fm.lead_time_days));
        }
      },

      onPromisedEdit() {
        const fm = this.fo.form;
        fm.promisedManual = true;
        if (fm.order_date && fm.promised_date) {
          const d = f().daysBetween(fm.order_date, fm.promised_date);
          if (d !== null && d > 0) fm.lead_time_days = d;
        }
      },

      resetPromised() {
        this.fo.form.promisedManual = false;
        this.syncPromised();
      },

      supplierName(id) {
        const s = (this.meta.suppliers || []).find((x) => x.supplier_id === id);
        return s ? s.supplier_name : id || "–";
      },

      foReady() {
        const fm = this.fo.form;
        return fm.sku && fm.dc_id && Number(fm.units) > 0 && (!fm.lead_time_days || Number(fm.lead_time_days) > 0);
      },

      async saveFo() {
        if (!this.foReady()) return;
        const fm = this.fo.form;
        this.fo.saving = true;
        try {
          let row;
          if (this.fo.mode === "edit") {
            row = await window.api.patch("/factory-orders/" + encodeURIComponent(this.fo.id), {
              units: Number(fm.units), lead_time_days: fm.lead_time_days ? Number(fm.lead_time_days) : undefined,
              promised_date: fm.promised_date || undefined, order_date: fm.order_date || undefined,
              supplier_id: fm.supplier_id || undefined, notes: fm.notes || null,
            });
            this.toast("ok", "Factory order " + this.fo.id + " updated");
          } else {
            row = await window.api.post("/factory-orders", {
              sku: fm.sku, dc_id: fm.dc_id, supplier_id: fm.supplier_id || undefined, units: Number(fm.units),
              lead_time_days: fm.lead_time_days ? Number(fm.lead_time_days) : undefined, order_date: fm.order_date || undefined,
              notes: fm.notes || undefined, source: "User",
            });
            this.toast("ok", "Factory order " + ((row && row.order_id) || "") + " proposed - awaiting approval");
          }
          this.fo.saved = Object.assign({ sku: fm.sku, dc_id: fm.dc_id, units: fm.units, promised_date: fm.promised_date }, row || {});
          this.afterWrite();
          this.loadFoEffect();
        } catch (e) {
          this.toast("error", e.message);
        } finally {
          this.fo.saving = false;
        }
      },

      async loadFoEffect() {
        const s = this.fo.saved;
        if (!s) return;
        this.fo.effectLoading = true;
        try {
          const d = await window.api.get("/inventory/" + encodeURIComponent(s.sku));
          const proj = window.api.asList(d && (d.projection || d.projections)).filter((p) => p.dc_id === s.dc_id);
          const pos = window.api.asList(d && (d.positions || d.inventory)).find((p) => p.dc_id === s.dc_id) || null;
          this.fo.effect = { position: pos };
          this.$nextTick(() => {
            window.charts.projection("ch-fo-effect", proj);
            const arrive = String(s.promised_date || "").slice(0, 10);
            const el = document.getElementById("ch-fo-effect");
            const inst = el && window.echarts && window.echarts.getInstanceByDom(el);
            if (inst && arrive) {
              inst.setOption({ series: [{ markLine: { symbol: "none", label: { formatter: "this order arrives", color: getComputedStyle(document.documentElement).getPropertyValue("--ink-2") }, lineStyle: { type: "dashed", color: getComputedStyle(document.documentElement).getPropertyValue("--ink-muted") }, data: [{ xAxis: arrive }] } }] });
            }
          });
        } catch (e) {
          this.fo.effect = { error: e.message };
        } finally {
          this.fo.effectLoading = false;
        }
      },

      closeFo() {
        this.fo.open = false;
        window.charts.dispose("ch-fo-effect");
        if (this.lastFocus) this.lastFocus.focus();
      },

      foActions(row) {
        switch (row.status) {
          case "Proposed": return ["edit", "approve", "reject", "delete"];
          case "Approved": return ["edit", "received", "cancel"];
          default: return [];
        }
      },

      async foAction(row, act) {
        const id = row.order_id;
        if (act === "edit") return this.openFo(null, row);
        if (act === "approve" || act === "reject" || act === "cancel" || act === "delete") return this.openConfirm("factory_order", act, row);
        try {
          await window.api.patch("/factory-orders/" + encodeURIComponent(id), { status: "Received" });
          this.toast("ok", id + " marked received");
          this.afterWrite();
        } catch (e) {
          this.toast("error", e.message);
        }
      },

      /* ---------- product search combobox (shared by both modals) ---------- */
      pickerSearch(which) {
        const st = this[which].picker;
        st.open = true;
        st.active = -1;
        clearTimeout(st.timer);
        const q = st.query.trim();
        if (q.length < 2) { st.results = []; return; }
        st.timer = setTimeout(async () => {
          st.loading = true;
          try {
            st.results = window.api.asList(await window.api.get("/products", { q }));
          } catch (e) {
            st.results = [];
            this.toast("error", e.message);
          } finally {
            st.loading = false;
          }
        }, 250);
      },

      pickerKey(which, evt) {
        const st = this[which].picker;
        if (!st.open || !st.results.length) return;
        if (evt.key === "ArrowDown") { st.active = Math.min(st.results.length - 1, st.active + 1); evt.preventDefault(); }
        if (evt.key === "ArrowUp") { st.active = Math.max(0, st.active - 1); evt.preventDefault(); }
        if (evt.key === "Enter" && st.active >= 0) { this.pickProduct(which, st.results[st.active]); evt.preventDefault(); }
        if (evt.key === "Escape") { st.open = false; evt.stopPropagation(); }
      },

      pickProduct(which, p) {
        const fm = this[which].form;
        fm.sku = p.sku;
        fm.product_name = p.product_name;
        fm.case_pack = p.case_pack || 1;
        if (fm.units && fm.case_pack > 1) fm.units = Math.max(fm.case_pack, Math.round(fm.units / fm.case_pack) * fm.case_pack);
        const st = this[which].picker;
        st.query = p.sku + " - " + p.product_name;
        st.open = false;
        if (which === "mv") this.scheduleEvaluate();
      },

      casePackHint(form) {
        const cp = Number(form.case_pack) || 1;
        const u = Number(form.units) || 0;
        if (cp <= 1 || !u) return "";
        if (u % cp) return "Not a multiple of the case pack (" + cp + ")";
        return u / cp + " case" + (u / cp === 1 ? "" : "s") + " of " + cp;
      },

      /* ---------- approve / reject / cancel / delete confirmation ---------- */
      openConfirm(kind, action, record) {
        this.lastFocus = document.activeElement;
        this.confirm = { open: true, kind, action, record, econ: kind === "movement" ? econOf(record) : null, busy: false };
        this.$nextTick(() => focusFirst(this.$refs.confirmModal));
      },

      confirmTitle() {
        const what = this.confirm.kind === "movement" ? "stock move" : "factory order";
        return { approve: "Approve " + what, reject: "Reject " + what, cancel: "Cancel " + what, delete: "Delete " + what }[this.confirm.action] || "";
      },

      confirmBlocked() {
        return this.confirm.kind === "movement" && this.confirm.action === "approve" && !ruleOk(this.confirm.econ);
      },

      async doConfirm() {
        if (this.confirmBlocked()) return;
        const c = this.confirm;
        const base = c.kind === "movement" ? "/movements/" : "/factory-orders/";
        const id = c.kind === "movement" ? c.record.movement_id : c.record.order_id;
        c.busy = true;
        try {
          if (c.action === "approve" || c.action === "reject") await window.api.post(base + encodeURIComponent(id) + "/" + c.action, {});
          else if (c.action === "cancel") await window.api.patch(base + encodeURIComponent(id), { status: "Cancelled" });
          else if (c.action === "delete") await window.api.del(base + encodeURIComponent(id));
          const past = { approve: "approved", reject: "rejected", cancel: "cancelled", delete: "deleted" }[c.action];
          this.toast("ok", id + " " + past + (c.action === "approve" ? " - projections recalculated" : ""));
          this.chat.messages.forEach((m) => (m.proposals || []).forEach((p) => { if (p.id === id) p.done = past; }));
          this.confirm.open = false;
          if (this.lastFocus) this.lastFocus.focus();
          this.afterWrite();
        } catch (e) {
          this.toast("error", e.message);
        } finally {
          c.busy = false;
        }
      },

      closeConfirm() {
        this.confirm.open = false;
        if (this.lastFocus) this.lastFocus.focus();
      },

      /* ---------- assistant ---------- */
      openChat() {
        this.lastFocus = document.activeElement;
        this.chat.open = true;
        this.$nextTick(() => { if (this.$refs.chatInput) this.$refs.chatInput.focus(); });
      },

      closeChat() {
        this.chat.open = false;
        if (this.lastFocus) this.lastFocus.focus();
      },

      async sendChat(text) {
        const content = (text !== undefined ? text : this.chat.input).trim();
        if (!content || this.chat.busy) return;
        this.chat.input = "";
        this.chat.messages.push({ role: "user", content });
        this.chat.busy = true;
        this.scrollChat();
        try {
          const history = this.chat.messages.filter((m) => !m.error).map((m) => ({ role: m.role, content: m.content }));
          const r = (await window.api.chat(history)) || {};
          this.chat.messages.push({
            role: "assistant", content: r.reply || "(no reply)",
            genie: window.api.asList(r.genie), proposals: window.api.asList(r.proposals).map((p) => Object.assign({ done: "" }, p)),
          });
          if ((r.proposals || []).length) this.afterWrite();
        } catch (e) {
          this.chat.messages.push({ role: "assistant", content: "Sorry - " + e.message, error: true });
        } finally {
          this.chat.busy = false;
          this.scrollChat();
        }
      },

      chatKey(evt) {
        if (evt.shiftKey || evt.isComposing) return;
        evt.preventDefault();
        this.sendChat();
      },

      scrollChat() {
        this.$nextTick(() => { const el = this.$refs.chatBody; if (el) el.scrollTop = el.scrollHeight; });
      },

      async reviewProposal(p, action) {
        const kind = p.kind === "factory_order" ? "factory_order" : "movement";
        const path = kind === "movement" ? "/movements" : "/factory-orders";
        try {
          const rows = window.api.asList(await window.api.get(path, { status: "Proposed" }));
          const idKey = kind === "movement" ? "movement_id" : "order_id";
          const rec = rows.find((r) => r[idKey] === p.id);
          if (!rec) { this.toast("error", p.id + " is no longer awaiting approval"); p.done = "no longer pending"; return; }
          this.openConfirm(kind, action, rec);
        } catch (e) {
          this.toast("error", e.message);
        }
      },

      /* ---------- keyboard ---------- */
      onEscape() {
        if (this.confirm.open) return this.closeConfirm();
        if (this.mv.open) return this.closeMove();
        if (this.fo.open) return this.closeFo();
        if (this.chat.open) return this.closeChat();
        if (this.detail.open) return this.closeDetail();
      },

      trap(evt, ref) { trapFocus(evt, this.$refs[ref]); },
    }));
  });
})();
