'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const Scheduling = require('../app/static/dashboard-scheduling.js');

function makeClock() {
  let time = 0;
  let nextTimerId = 1;
  const timers = new Map();
  return {
    now: () => time,
    setTimeout: (callback, delay) => {
      const id = nextTimerId++;
      timers.set(id, { at: time + delay, callback });
      return id;
    },
    clearTimeout: id => timers.delete(id),
    advance: async milliseconds => {
      const target = time + milliseconds;
      while (true) {
        const due = [...timers.entries()]
          .filter(([, timer]) => timer.at <= target)
          .sort(([, left], [, right]) => left.at - right.at)[0];
        if (!due) break;
        const [id, timer] = due;
        timers.delete(id);
        time = timer.at;
        timer.callback();
        await Promise.resolve();
      }
      time = target;
      await Promise.resolve();
    },
    pendingCount: () => timers.size
  };
}

function deferred() {
  let resolve;
  const promise = new Promise(nextResolve => { resolve = nextResolve; });
  return { promise, resolve };
}

test('poll scheduler waits 60 seconds after each poll completes', async () => {
  const clock = makeClock();
  const calls = [];
  const first = deferred();
  const second = deferred();
  const scheduler = Scheduling.createPollScheduler({
    intervalMs: 60_000,
    now: clock.now,
    setTimeout: clock.setTimeout,
    clearTimeout: clock.clearTimeout,
    onPoll: () => {
      calls.push(clock.now());
      return calls.length === 1 ? first.promise : second.promise;
    }
  });

  scheduler.start();
  await clock.advance(60_000);
  assert.deepEqual(calls, [60_000]);

  await clock.advance(120_000);
  assert.deepEqual(calls, [60_000]);

  first.resolve();
  await Promise.resolve();
  assert.equal(scheduler.lastCompletionAt, 180_000);
  await clock.advance(59_999);
  assert.deepEqual(calls, [60_000]);
  await clock.advance(1);
  assert.deepEqual(calls, [60_000, 240_000]);

  second.resolve();
  await Promise.resolve();
});

test('hidden pages cancel future polls and visible pages use the remaining delay', async () => {
  const clock = makeClock();
  const calls = [];
  const first = deferred();
  const scheduler = Scheduling.createPollScheduler({
    intervalMs: 60_000,
    now: clock.now,
    setTimeout: clock.setTimeout,
    clearTimeout: clock.clearTimeout,
    onPoll: () => {
      calls.push(clock.now());
      return first.promise;
    }
  });

  scheduler.start();
  await clock.advance(60_000);
  first.resolve();
  await Promise.resolve();
  assert.equal(scheduler.lastCompletionAt, 60_000);

  await clock.advance(20_000);
  scheduler.setHidden(true);
  assert.equal(clock.pendingCount(), 0);
  await clock.advance(30_000);
  assert.deepEqual(calls, [60_000]);

  scheduler.setHidden(false);
  assert.equal(clock.pendingCount(), 1);
  await clock.advance(9_999);
  assert.deepEqual(calls, [60_000]);
  await clock.advance(1);
  assert.deepEqual(calls, [60_000, 120_000]);
});

test('visible pages refresh immediately when the last poll is already stale', async () => {
  const clock = makeClock();
  const calls = [];
  const first = deferred();
  const second = deferred();
  const scheduler = Scheduling.createPollScheduler({
    intervalMs: 60_000,
    now: clock.now,
    setTimeout: clock.setTimeout,
    clearTimeout: clock.clearTimeout,
    onPoll: () => {
      calls.push(clock.now());
      return calls.length === 1 ? first.promise : second.promise;
    }
  });

  scheduler.start();
  await clock.advance(60_000);
  first.resolve();
  await Promise.resolve();
  scheduler.setHidden(true);
  await clock.advance(60_000);
  scheduler.setHidden(false);

  assert.deepEqual(calls, [60_000, 120_000]);
  second.resolve();
  await Promise.resolve();
});

test('initial load completion anchors a hidden scheduler before visibility catch-up', async () => {
  const clock = makeClock();
  const calls = [];
  const scheduler = Scheduling.createPollScheduler({
    intervalMs: 60_000,
    now: clock.now,
    setTimeout: clock.setTimeout,
    clearTimeout: clock.clearTimeout,
    hidden: true,
    onPoll: () => {
      calls.push(clock.now());
    }
  });

  scheduler.start({ completedAt: clock.now() });
  await clock.advance(5 * 60_000);
  assert.deepEqual(calls, []);

  scheduler.setHidden(false);
  assert.deepEqual(calls, [5 * 60_000]);
});

test('limited fan-out keeps at most three workers active and preserves failures', async () => {
  const pending = new Map();
  const started = [];
  let active = 0;
  let maximum = 0;
  const fanOut = Scheduling.runLimitedFanOut(
    ['a', 'b', 'c', 'd', 'e'],
    item => {
      started.push(item);
      active += 1;
      maximum = Math.max(maximum, active);
      return new Promise((resolve, reject) => {
        pending.set(item, { resolve: () => { active -= 1; resolve(item); }, reject: () => { active -= 1; reject(new Error(`${item} failed`)); } });
      });
    },
    { concurrency: 3 }
  );

  await Promise.resolve();
  assert.deepEqual(started, ['a', 'b', 'c']);
  assert.equal(maximum, 3);

  pending.get('a').resolve();
  pending.get('b').reject();
  pending.get('c').resolve();
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(started, ['a', 'b', 'c', 'd', 'e']);

  pending.get('d').resolve();
  pending.get('e').resolve();
  const results = await fanOut;
  assert.equal(maximum, 3);
  assert.deepEqual(results.map(result => result.status), [
    'fulfilled', 'rejected', 'fulfilled', 'fulfilled', 'fulfilled'
  ]);
});

test('aborting limited fan-out prevents queued workers from starting', async () => {
  const controller = new AbortController();
  const started = [];
  const fanOut = Scheduling.runLimitedFanOut(
    ['a', 'b', 'c', 'd', 'e'],
    (item, signal) => new Promise((resolve, reject) => {
      started.push(item);
      signal.addEventListener('abort', () => {
        const error = new Error('aborted');
        error.name = 'AbortError';
        reject(error);
      }, { once: true });
    }),
    { concurrency: 3, signal: controller.signal }
  );

  await Promise.resolve();
  assert.deepEqual(started, ['a', 'b', 'c']);
  controller.abort();
  await assert.rejects(fanOut, { name: 'AbortError' });
  await Promise.resolve();
  assert.deepEqual(started, ['a', 'b', 'c']);
});
