'use strict';

(function initTrendSelection(root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  if (root) root.DashboardTrendSelection = api;
})(typeof window !== 'undefined' ? window : globalThis, () => {
  const ALL_MODELS_SELECTION = Symbol('all-models');
  const ALL_MODELS_OPTION_VALUE = 'all';
  const MODEL_OPTION_PREFIX = 'model:';
  const LEGACY_ALL_MODELS_VALUE = '__all_models__';

  function isAllModels(selection) {
    return selection === ALL_MODELS_SELECTION;
  }

  function encodeOptionValue(selection) {
    if (isAllModels(selection)) return ALL_MODELS_OPTION_VALUE;
    return `${MODEL_OPTION_PREFIX}${encodeURIComponent(String(selection))}`;
  }

  function decodeOptionValue(value) {
    if (value === ALL_MODELS_OPTION_VALUE) return ALL_MODELS_SELECTION;
    if (!String(value).startsWith(MODEL_OPTION_PREFIX)) return null;
    return decodeURIComponent(String(value).slice(MODEL_OPTION_PREFIX.length));
  }

  function resolveStoredSelection(models, storedModel, storedAllModels) {
    const available = new Set((models || []).filter(Boolean));
    if (!available.size) return null;
    if (storedAllModels === true) return ALL_MODELS_SELECTION;
    if (storedAllModels === false && storedModel && available.has(storedModel)) return storedModel;
    if (storedAllModels === null && storedModel === LEGACY_ALL_MODELS_VALUE) return ALL_MODELS_SELECTION;
    if (storedModel && available.has(storedModel)) return storedModel;
    return null;
  }

  function requestModelsForSelection(selection, models) {
    if (!isAllModels(selection)) return [selection];
    return (models || []).filter(Boolean);
  }

  return {
    ALL_MODELS_SELECTION,
    LEGACY_ALL_MODELS_VALUE,
    isAllModels,
    encodeOptionValue,
    decodeOptionValue,
    resolveStoredSelection,
    requestModelsForSelection
  };
});
