'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const TrendSelection = require('../app/static/trend-selection.js');

test('real __all_models__ model and all-models option have distinct values', () => {
  const allValue = TrendSelection.encodeOptionValue(TrendSelection.ALL_MODELS_SELECTION);
  const modelValue = TrendSelection.encodeOptionValue('__all_models__');
  assert.notEqual(allValue, modelValue);
  assert.equal(TrendSelection.decodeOptionValue(modelValue), '__all_models__');
  assert.equal(TrendSelection.decodeOptionValue(allValue), TrendSelection.ALL_MODELS_SELECTION);
});

test('real __all_models__ model is requested as a single model', () => {
  assert.deepEqual(
    TrendSelection.requestModelsForSelection('__all_models__', ['alpha', '__all_models__']),
    ['__all_models__']
  );
});

test('all-models selection requests every real model', () => {
  assert.deepEqual(
    TrendSelection.requestModelsForSelection(TrendSelection.ALL_MODELS_SELECTION, ['alpha', '__all_models__']),
    ['alpha', '__all_models__']
  );
});

test('new storage restores real __all_models__ while legacy storage restores all models', () => {
  const models = ['alpha', '__all_models__'];
  assert.equal(
    TrendSelection.resolveStoredSelection(models, '__all_models__', false),
    '__all_models__'
  );
  assert.equal(
    TrendSelection.resolveStoredSelection(models, '__all_models__', null),
    TrendSelection.ALL_MODELS_SELECTION
  );
});
