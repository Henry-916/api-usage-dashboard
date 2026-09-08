'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const TrendCache = require('../app/static/trend-cache.js');

function makeClock() {
  let time = 0;
  return {
    now: () => time,
    advance: milliseconds => { time += milliseconds; }
  };
}

test('fresh responses are reused without cloning', () => {
  const clock = makeClock();
  const cache = TrendCache.createTrendCache({ ttlMs: 45, now: clock.now });
  const response = { range: {}, items: [{ date: 'today' }] };

  cache.set('alpha', response);
  assert.strictEqual(cache.get('alpha'), response);
  assert.deepEqual(cache.plan(['alpha', 'beta']), {
    cachedModels: ['alpha'],
    missingModels: ['beta']
  });
});

test('defaults provide a 45-second TTL and 32-entry capacity', () => {
  const clock = makeClock();
  const cache = TrendCache.createTrendCache({ now: clock.now });

  for (let index = 0; index < TrendCache.DEFAULT_MAX_ENTRIES; index += 1) {
    cache.set(`model-${index}`, { items: [index] });
  }
  assert.equal(cache.size, 32);

  clock.advance(TrendCache.DEFAULT_TTL_MS - 1);
  assert.ok(cache.get('model-0'));
  clock.advance(1);
  assert.equal(cache.get('model-0'), undefined);
  assert.equal(cache.size, 0);
});

test('expired responses miss and are removed', () => {
  const clock = makeClock();
  const cache = TrendCache.createTrendCache({ ttlMs: 45, now: clock.now });
  cache.set('alpha', { items: [] });

  clock.advance(45);
  assert.equal(cache.get('alpha'), undefined);
  assert.equal(cache.size, 0);
});

test('undefined failed responses are not cached', () => {
  const cache = TrendCache.createTrendCache();
  cache.set('failed-model', undefined);
  assert.equal(cache.get('failed-model'), undefined);
  assert.equal(cache.size, 0);
});

test('plan ignores empty and duplicate model names', () => {
  const cache = TrendCache.createTrendCache();
  cache.set('alpha', { items: [] });

  assert.deepEqual(cache.plan(['', 'alpha', 'alpha', 'beta', null]), {
    cachedModels: ['alpha'],
    missingModels: ['beta']
  });
});

test('oldest entries are evicted at the capacity limit and expired entries are cleaned', () => {
  const clock = makeClock();
  const cache = TrendCache.createTrendCache({ ttlMs: 45, maxEntries: 2, now: clock.now });
  cache.set('alpha', { items: ['a'] });
  cache.set('beta', { items: ['b'] });
  assert.strictEqual(cache.get('alpha').items[0], 'a');
  cache.set('gamma', { items: ['g'] });

  assert.equal(cache.get('beta'), undefined);
  assert.ok(cache.get('alpha'));
  assert.ok(cache.get('gamma'));

  clock.advance(45);
  assert.equal(cache.size, 0);
});
