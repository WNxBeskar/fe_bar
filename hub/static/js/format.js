/* Formatting helpers (classic script; exposes window.fmt). */
(function () {
  "use strict";

  const DC = {
    "DC-MEM": { name: "Memphis", light: "#2a78d6", dark: "#3987e5" },
    "DC-NOT": { name: "Nottingham", light: "#eb6834", dark: "#d95926" },
    "DC-EUR": { name: "Rotterdam", light: "#1baf7a", dark: "#199e70" },
    "DC-SYD": { name: "Sydney", light: "#eda100", dark: "#c98500" },
  };
  const DC_ORDER = ["DC-MEM", "DC-NOT", "DC-EUR", "DC-SYD"];

  function isNum(v) {
    return v !== null && v !== undefined && v !== "" && !Number.isNaN(Number(v));
  }

  function gbp(v, compact) {
    if (!isNum(v)) return "–";
    const n = Number(v);
    if (compact) {
      const a = Math.abs(n);
      const sign = n < 0 ? "-" : "";
      if (a >= 1e6) return sign + "£" + (a / 1e6).toFixed(a >= 1e7 ? 1 : 2).replace(/\.0+$/, "") + "M";
      if (a >= 1e3) return sign + "£" + (a / 1e3).toFixed(a >= 1e5 ? 0 : 1).replace(/\.0$/, "") + "k";
      return sign + "£" + a.toFixed(0);
    }
    return n.toLocaleString("en-GB", { style: "currency", currency: "GBP", maximumFractionDigits: Math.abs(n) < 100 ? 2 : 0 });
  }

  function num(v, digits) {
    if (!isNum(v)) return "–";
    return Number(v).toLocaleString("en-GB", { maximumFractionDigits: digits === undefined ? 0 : digits });
  }

  function compactNum(v) {
    if (!isNum(v)) return "–";
    const n = Number(v);
    const a = Math.abs(n);
    if (a >= 1e6) return (n / 1e6).toFixed(1).replace(/\.0$/, "") + "M";
    if (a >= 1e3) return (n / 1e3).toFixed(1).replace(/\.0$/, "") + "k";
    return num(n);
  }

  function pct(v, digits) {
    if (!isNum(v)) return "–";
    return (Number(v) * 100).toFixed(digits === undefined ? 1 : digits) + "%";
  }

  function date(v) {
    if (!v) return "–";
    const d = new Date(String(v).length <= 10 ? v + "T00:00:00Z" : v);
    if (Number.isNaN(d.getTime())) return String(v);
    return d.toLocaleDateString("en-GB", { day: "2-digit", month: "short", year: "numeric", timeZone: "UTC" });
  }

  function shortDate(v) {
    if (!v) return "–";
    const d = new Date(String(v).length <= 10 ? v + "T00:00:00Z" : v);
    if (Number.isNaN(d.getTime())) return String(v);
    return d.toLocaleDateString("en-GB", { day: "2-digit", month: "short", timeZone: "UTC" });
  }

  function isoDate(d) {
    return d.toISOString().slice(0, 10);
  }

  function addDays(iso, days) {
    if (!iso) return "";
    const d = new Date(iso + "T00:00:00Z");
    d.setUTCDate(d.getUTCDate() + Number(days || 0));
    return isoDate(d);
  }

  function daysBetween(a, b) {
    if (!a || !b) return null;
    return Math.round((new Date(b + "T00:00:00Z") - new Date(a + "T00:00:00Z")) / 86400000);
  }

  function dcName(id) {
    return (DC[id] && DC[id].name) || id || "–";
  }

  function dcColor(id, theme) {
    const d = DC[id];
    if (!d) return theme === "dark" ? "#898781" : "#898781";
    return theme === "dark" ? d.dark : d.light;
  }

  /* Risk level for a stockout probability: icon + label + reserved status colour. */
  function riskLevel(p) {
    if (!isNum(p)) return { cls: "good", icon: "✓", label: "–" };
    const v = Number(p);
    if (v >= 0.75) return { cls: "critical", icon: "▲", label: "Very high" };
    if (v >= 0.5) return { cls: "serious", icon: "▲", label: "High" };
    if (v >= 0.2) return { cls: "warning", icon: "●", label: "Medium" };
    return { cls: "good", icon: "✓", label: "Low" };
  }

  const STATUS = {
    Proposed: { cls: "proposed", icon: "◔" },
    Approved: { cls: "approved", icon: "✓" },
    "In Transit": { cls: "transit", icon: "➜" },
    Received: { cls: "received", icon: "■" },
    Rejected: { cls: "rejected", icon: "✕" },
    Cancelled: { cls: "cancelled", icon: "–" },
  };

  function status(s) {
    return STATUS[s] || { cls: "", icon: "•" };
  }

  function initials(email) {
    if (!email) return "?";
    const name = String(email).split("@")[0];
    const parts = name.split(/[._-]+/).filter(Boolean);
    return ((parts[0] || "?")[0] + ((parts[1] || "")[0] || "")).toUpperCase();
  }

  function escapeHtml(s) {
    return String(s === null || s === undefined ? "" : s)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }

  /* Minimal, safe markdown: escapes HTML first, then paragraphs, bullets, **bold**, `code`. */
  function markdown(src) {
    const lines = escapeHtml(src || "").split(/\r?\n/);
    let html = "";
    let inList = false;
    let para = [];
    const inline = (t) => t.replace(/\*\*(.+?)\*\*/g, "<b>$1</b>").replace(/`([^`]+)`/g, "<code>$1</code>");
    const flush = () => {
      if (para.length) {
        html += "<p>" + inline(para.join(" ")) + "</p>";
        para = [];
      }
    };
    for (const raw of lines) {
      const line = raw.trim();
      const m = line.match(/^(?:[-*•]|\d+\.)\s+(.*)$/);
      if (m) {
        flush();
        if (!inList) { html += "<ul>"; inList = true; }
        html += "<li>" + inline(m[1]) + "</li>";
      } else if (!line) {
        flush();
        if (inList) { html += "</ul>"; inList = false; }
      } else {
        if (inList) { html += "</ul>"; inList = false; }
        para.push(line.replace(/^#+\s*/, ""));
      }
    }
    flush();
    if (inList) html += "</ul>";
    return html;
  }

  function cell(v) {
    if (v === null || v === undefined) return "–";
    if (typeof v === "number") return Math.abs(v) >= 1000 ? num(v) : num(v, 3);
    const s = String(v);
    if (/^-?\d+(\.\d+)?(E-?\d+)?$/i.test(s)) {
      const n = Number(s);
      return Math.abs(n) >= 1000 ? num(n) : num(n, 3);
    }
    return s;
  }

  window.fmt = {
    DC, DC_ORDER, isNum, gbp, num, compactNum, pct, date, shortDate, isoDate, addDays, daysBetween,
    dcName, dcColor, riskLevel, status, initials, escapeHtml, markdown, cell,
  };
})();
