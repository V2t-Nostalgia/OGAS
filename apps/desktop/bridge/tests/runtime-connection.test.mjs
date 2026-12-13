import assert from 'node:assert/strict';
import test from 'node:test';
import { runtimeConnector, runtimeLabel, needsRuntimeCheck } from '../js/logic/runtime-connection.js';
import { createAppI18n } from '../js/locales/index.js';

test('connection polling ends and a later click follows the original job without a second POST', async () => {
  const session = { session_id: 'a' };
  const job = { job_id: 'connect-1', state: 'running', kind: 'connect_game' };
  let posts = 0, polls = 0;
  const reconnect = runtimeConnector({
    t: key => key, store: { get: () => ({ data: { session } }) }, data: { refresh() {} },
    api: {
      async post(path) { posts++; assert.equal(path, 'connect'); return { ok: true, data: { job } }; },
      async get(path, opts) {
        assert.equal(path, 'jobs/connect-1');
        assert.equal(opts.timeoutMs, 2500);
        if (++polls <= 5) return { ok: false, error: { kind: 'transport' } };
        return { ok: true, data: { job: { ...job, state: 'completed', result: { session: { write_allowed: true } } } } };
      },
    },
  }, async () => {});
  assert.equal((await reconnect()).error.message, 'set.connection_pending');
  assert.equal(polls, 5);
  assert.equal((await reconnect()).ok, true);
  assert.equal(posts, 1);
});

test('unavailable, recovered and revoked are separate presentations in both languages', async () => {
  const lost = { reason: 'Current native authority unavailable' };
  const revoked = { ...lost, autonomy_revocation_reason: 'multiplayer_host_attempt' };
  assert.equal(needsRuntimeCheck(lost), true);
  assert.equal(needsRuntimeCheck(revoked), false);
  for (const locale of ['zh-CN', 'en']) {
    const { t } = await createAppI18n(locale);
    assert.match(runtimeLabel(t, lost), /重新连接运行库|Reconnect to runtime/);
    assert.match(runtimeLabel(t, revoked), /重启|重新启动|restart OGAS/);
    assert.match(runtimeLabel(t, { write_allowed: true }), /已连接|connected/);
  }
});
