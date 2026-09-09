'use strict';

(function initDashboardScheduling(root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  if (root) root.DashboardScheduling = api;
})(typeof window !== 'undefined' ? window : globalThis, () => {
  const DEFAULT_POLL_INTERVAL_MS = 60_000;

  function createAbortError() {
    const error = new Error('The operation was aborted');
    error.name = 'AbortError';
    return error;
  }

  function runLimitedFanOut(items, worker, {
    concurrency = 3,
    signal = null
  } = {}) {
    if (typeof worker !== 'function') {
      return Promise.reject(new TypeError('worker must be a function'));
    }

    const workItems = Array.from(items || []);
    const numericConcurrency = Number(concurrency);
    const limit = Number.isFinite(numericConcurrency) && numericConcurrency > 0
      ? Math.max(1, Math.floor(numericConcurrency))
      : 1;

    return new Promise((resolve, reject) => {
      const results = new Array(workItems.length);
      let nextIndex = 0;
      let active = 0;
      let settled = 0;
      let finished = false;

      const cleanup = () => {
        signal?.removeEventListener('abort', onAbort);
      };

      const onAbort = () => {
        if (finished) return;
        finished = true;
        cleanup();
        // Active workers receive the same signal. Rejecting immediately also
        // lets a newly selected model start without waiting for old requests to
        // finish their network teardown.
        reject(createAbortError());
      };

      const finishIfComplete = () => {
        if (finished || active !== 0 || settled !== workItems.length) return;
        finished = true;
        cleanup();
        resolve(results);
      };

      const launch = () => {
        if (finished) return;
        while (!finished && active < limit && nextIndex < workItems.length) {
          const index = nextIndex++;
          active += 1;
          Promise.resolve()
            .then(() => worker(workItems[index], signal))
            .then(
              value => { results[index] = { status: 'fulfilled', value }; },
              reason => { results[index] = { status: 'rejected', reason }; }
            )
            .finally(() => {
              active -= 1;
              settled += 1;
              if (finished) return;
              finishIfComplete();
              if (!finished) launch();
            });
        }
        finishIfComplete();
      };

      if (signal?.aborted) {
        onAbort();
        return;
      }
      signal?.addEventListener('abort', onAbort, { once: true });
      launch();
    });
  }

  function createPollScheduler({
    intervalMs = DEFAULT_POLL_INTERVAL_MS,
    now = () => Date.now(),
    setTimeout: scheduleTimeout = globalThis.setTimeout,
    clearTimeout: cancelTimeout = globalThis.clearTimeout,
    onPoll = () => undefined,
    hidden = false
  } = {}) {
    const numericInterval = Number(intervalMs);
    const interval = Number.isFinite(numericInterval) && numericInterval >= 0
      ? numericInterval
      : DEFAULT_POLL_INTERVAL_MS;

    let started = false;
    let running = false;
    let isHidden = Boolean(hidden);
    let timer = null;
    let generation = 0;
    let lastCompletionAt = null;

    function clearScheduledPoll() {
      if (timer === null) return;
      cancelTimeout(timer);
      timer = null;
    }

    function schedule(delay) {
      if (!started || isHidden || running) return;
      clearScheduledPoll();
      const scheduledGeneration = ++generation;
      timer = scheduleTimeout(() => {
        timer = null;
        if (!started || isHidden || running || scheduledGeneration !== generation) return;
        void runPoll();
      }, Math.max(0, delay));
    }

    async function runPoll() {
      if (!started || isHidden || running) return;
      clearScheduledPoll();
      running = true;
      try {
        await onPoll();
      } catch (_) {
        // A failed poll is still a completed poll. The page-level loaders own
        // their error messages, while the scheduler must keep its cadence.
      } finally {
        running = false;
        lastCompletionAt = Number(now());
        if (started && !isHidden) schedule(interval);
      }
    }

    function start({ completedAt = null } = {}) {
      if (started) return;
      started = true;
      if (lastCompletionAt === null) {
        lastCompletionAt = completedAt === null ? Number(now()) : Number(completedAt);
      }
      if (!isHidden) schedule(interval);
    }

    function stop() {
      started = false;
      generation += 1;
      clearScheduledPoll();
    }

    function setHidden(nextHidden) {
      isHidden = Boolean(nextHidden);
      if (isHidden) {
        generation += 1;
        clearScheduledPoll();
        return;
      }
      if (!started || running) return;
      if (lastCompletionAt === null) {
        schedule(interval);
        return;
      }
      const elapsed = Math.max(0, Number(now()) - lastCompletionAt);
      if (elapsed >= interval) {
        void runPoll();
      } else {
        schedule(interval - elapsed);
      }
    }

    return {
      start,
      stop,
      setHidden,
      runNow: runPoll,
      get running() {
        return running;
      },
      get lastCompletionAt() {
        return lastCompletionAt;
      }
    };
  }

  return {
    DEFAULT_POLL_INTERVAL_MS,
    createAbortError,
    createPollScheduler,
    runLimitedFanOut
  };
});
