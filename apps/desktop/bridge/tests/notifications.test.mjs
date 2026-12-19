import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createToastQueue, createEventCenter, isToastWorthy } from '../js/logic/notifications.js';

const ev = (seq, severity = 'notice', extra = {}) => ({ seq, severity, title: `e${seq}`, read: false, acknowledged: false, category: 'department', ...extra });

test('a new letter arriving during history pagination is the only live notification', () => {
  const center = createEventCenter();
  const live = [];
  for (const start of [1, 101, 201]) {
    const end = Math.min(204, start + 99);
    const events = Array.from({length: end - start + 1}, (_, i) => ev(start + i, 'notice', {kind: 'diplomacy_inbound'}));
    const page = center.ingest({events, latest_seq: end, ...(start === 1 ? {history_through: 203} : {})});
    live.push(...page.filter(center.isLive).map(e => e.seq));
    assert.equal(center.latestSeq, end);
  }
  assert.deepEqual(live, [204]);
  assert.equal(center.counts().unread, 204);
  assert.equal(center.ingest({events: [ev(204)], latest_seq: 204}).length, 0);
});

test('a quiet first poll does not silence the first subsequent letter', () => {
  const center = createEventCenter();
  center.ingest({events: [], history_through: 0, latest_seq: 0});
  const fresh = center.ingest({events: [ev(1)], history_through: 1, latest_seq: 1});
  assert.equal(center.isLive(fresh[0]), true);
});

test('toast worthiness', () => {
  assert.equal(isToastWorthy(ev(1, 'info')), false);
  assert.equal(isToastWorthy(ev(1, 'info', { requires_attention: true })), true);
  assert.equal(isToastWorthy(ev(1, 'warning')), true);
  assert.equal(isToastWorthy(ev(1, 'warning', { read: true })), false);
});

test('expiry retracts the toast but never marks the event read or acknowledged', () => {
  const center = createEventCenter();
  center.ingest({ events: [ev(1)], latest_seq: 1 });
  const q = createToastQueue({ durations: { notice: 1000 }, minGapMs: 0 });
  q.offer(center.get(1));
  assert.equal(q.tick(0).shown.length, 1);
  const { expired } = q.tick(1001);
  assert.equal(expired.length, 1);
  assert.equal(expired[0].reason, 'expired');
  assert.equal(center.get(1).read, false);
  assert.equal(center.get(1).acknowledged, false);
  assert.equal(center.counts().unread, 1);
  assert.equal(expired[0].event.read, false);
});

test('hover pauses the countdown and resume preserves remaining time', () => {
  const q = createToastQueue({ durations: { notice: 1000 }, minGapMs: 0 });
  q.offer(ev(1));
  q.tick(0);
  q.tick(400);
  q.pause(1, 400);
  assert.equal(q.tick(5000).expired.length, 0, 'paused toast does not expire');
  assert.ok(Math.abs(q.progress(1, 5000) - 0.6) < 1e-9);
  q.resume(1, 5000);
  assert.equal(q.tick(5500).expired.length, 0);
  assert.equal(q.tick(5601).expired.length, 1);
});

test('critical events persist until handled', () => {
  const q = createToastQueue({ minGapMs: 0 });
  q.offer(ev(9, 'critical'));
  q.tick(0);
  assert.equal(q.tick(10 * 60 * 1000).expired.length, 0);
  assert.equal(q.visible()[0].persistent, true);
  assert.equal(q.resolve(9).reason, 'resolved');
});

test('rate limiting: gap between toasts and max visible; overflow stays in the center', () => {
  const q = createToastQueue({ maxVisible: 2, minGapMs: 1000, maxQueue: 3, durations: { notice: 60000, warning: 60000 } });
  for (let i = 1; i <= 6; i++) q.offer(ev(i));
  assert.equal(q.tick(0).shown.length, 1);
  assert.equal(q.tick(500).shown.length, 0);
  assert.equal(q.tick(1000).shown.length, 1);
  assert.equal(q.tick(5000).shown.length, 0, 'max visible reached');
  assert.ok(q.overflow >= 1);
});

test('higher severity is shown first', () => {
  const q = createToastQueue({ minGapMs: 0, maxVisible: 1 });
  q.offer(ev(1, 'notice'));
  q.offer(ev(2, 'warning'));
  assert.equal(q.tick(0).shown[0].id, 2);
});

test('event center merges and counts; only explicit apply* changes read flags', () => {
  const c = createEventCenter();
  const fresh = c.ingest({ events: [ev(2), ev(1, 'warning', { requires_attention: true })], latest_seq: 2 });
  assert.deepEqual(fresh.map((e) => e.seq), [1, 2]);
  assert.equal(c.ingest({ events: [ev(2)], latest_seq: 2 }).length, 0);
  assert.equal(c.latestSeq, 2);
  assert.equal(c.counts().unread, 2);
  assert.equal(c.counts().attention, 1);
  c.applyRead([2]);
  assert.equal(c.counts().unread, 1);
  c.applyAck(1);
  assert.equal(c.counts().attention, 0);
  assert.deepEqual(c.list().map((e) => e.seq), [2, 1]);
});

test('closing a toast is not a read', () => {
  const c = createEventCenter();
  c.ingest({ events: [ev(1)] });
  const q = createToastQueue({ minGapMs: 0 });
  q.offer(c.get(1)); q.tick(0);
  assert.equal(q.close(1).reason, 'closed');
  assert.equal(c.get(1).read, false);
});
