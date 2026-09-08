'use strict';

(function initTrendCache(root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  if (root) root.DashboardTrendCache = api;
})(typeof window !== 'undefined' ? window : globalThis, () => {
  const DEFAULT_TTL_MS = 45_000;
  const DEFAULT_MAX_ENTRIES = 32;

  function createTrendCache({
    ttlMs = DEFAULT_TTL_MS,
    maxEntries = DEFAULT_MAX_ENTRIES,
    now = () => Date.now()
  } = {}) {
    const entries = new Map();
    const ttl = Math.max(0, Number(ttlMs) || 0);
    const capacity = Math.max(1, Math.floor(Number(maxEntries) || 1));

    function removeExpired() {
      const current = now();
      for (const [model, entry] of entries) {
        if (current - entry.createdAt >= ttl) entries.delete(model);
      }
    }

    function get(model) {
      const key = String(model ?? '');
      if (!key) return undefined;
      const entry = entries.get(key);
      if (!entry) return undefined;
      if (now() - entry.createdAt >= ttl) {
        entries.delete(key);
        return undefined;
      }
      // Touch fresh entries so the capacity limit behaves as an LRU limit.
      entries.delete(key);
      entries.set(key, entry);
      return entry.response;
    }

    function set(model, response) {
      const key = String(model ?? '');
      if (!key || response === undefined) return;
      entries.delete(key);
      entries.set(key, { response, createdAt: now() });
      removeExpired();
      while (entries.size > capacity) entries.delete(entries.keys().next().value);
    }

    function clear() {
      entries.clear();
    }

    function plan(models) {
      const cachedModels = [];
      const missingModels = [];
      const seen = new Set();
      for (const model of models || []) {
        const key = String(model ?? '');
        if (!key || seen.has(key)) continue;
        seen.add(key);
        if (get(key) === undefined) missingModels.push(key);
        else cachedModels.push(key);
      }
      return { cachedModels, missingModels };
    }

    return {
      get,
      set,
      clear,
      plan,
      get size() {
        removeExpired();
        return entries.size;
      }
    };
  }

  return {
    DEFAULT_TTL_MS,
    DEFAULT_MAX_ENTRIES,
    createTrendCache
  };
});
