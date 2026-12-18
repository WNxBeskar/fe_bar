/* API client (classic script; exposes window.api). Every call resolves to parsed JSON or throws an ApiError with
   the server's `detail`. Requests slower than 2 s raise a "waking the database" notice (Lakebase scales to zero). */
(function () {
  "use strict";

  class ApiError extends Error {
    constructor(message, status) {
      super(message);
      this.status = status;
    }
  }

  let inflightSlow = 0;
  const listeners = new Set();

  function notifySlow(delta) {
    inflightSlow = Math.max(0, inflightSlow + delta);
    listeners.forEach((fn) => {
      try { fn(inflightSlow > 0); } catch (e) { /* listener errors never break requests */ }
    });
  }

  function detailOf(body, status) {
    if (!body) return "Request failed (HTTP " + status + ")";
    if (typeof body === "string") return body.slice(0, 300);
    const d = body.detail;
    if (typeof d === "string") return d;
    if (Array.isArray(d)) {
      return d.map((x) => (x && x.msg ? (x.loc ? x.loc.slice(-1)[0] + ": " : "") + x.msg : JSON.stringify(x))).join("; ");
    }
    if (d) return JSON.stringify(d);
    return "Request failed (HTTP " + status + ")";
  }

  async function request(method, path, body, opts) {
    const options = opts || {};
    let slow = false;
    const timer = setTimeout(() => { slow = true; notifySlow(1); }, 2000);
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), options.timeoutMs || 120000);
    try {
      const res = await fetch(path, {
        method,
        headers: body !== undefined ? { "Content-Type": "application/json", Accept: "application/json" } : { Accept: "application/json" },
        body: body !== undefined ? JSON.stringify(body) : undefined,
        credentials: "same-origin",
        signal: controller.signal,
      });
      const text = await res.text();
      let data = null;
      if (text) {
        try { data = JSON.parse(text); } catch (e) { data = text; }
      }
      if (!res.ok) throw new ApiError(detailOf(data, res.status), res.status);
      return data;
    } catch (e) {
      if (e instanceof ApiError) throw e;
      if (e && e.name === "AbortError") throw new ApiError("The request timed out. Please try again.", 0);
      throw new ApiError("Network error: " + (e && e.message ? e.message : "request failed"), 0);
    } finally {
      clearTimeout(timer);
      clearTimeout(timeout);
      if (slow) notifySlow(-1);
    }
  }

  function qs(params) {
    const p = new URLSearchParams();
    Object.entries(params || {}).forEach(([k, v]) => {
      if (v !== null && v !== undefined && v !== "") p.set(k, v);
    });
    const s = p.toString();
    return s ? "?" + s : "";
  }

  /* Lists may come back as a bare array or wrapped ({items|rows|data}). */
  function asList(x) {
    if (Array.isArray(x)) return x;
    if (x && Array.isArray(x.items)) return x.items;
    if (x && Array.isArray(x.rows)) return x.rows;
    if (x && Array.isArray(x.data)) return x.data;
    return [];
  }

  window.api = {
    ApiError,
    asList,
    onSlow(fn) { listeners.add(fn); return () => listeners.delete(fn); },
    get: (path, params) => request("GET", "/api" + path + qs(params)),
    post: (path, body) => request("POST", "/api" + path, body === undefined ? {} : body),
    patch: (path, body) => request("PATCH", "/api" + path, body || {}),
    del: (path) => request("DELETE", "/api" + path),
    chat: (messages) => request("POST", "/api/chat", { messages }, { timeoutMs: 240000 }),
  };
})();
