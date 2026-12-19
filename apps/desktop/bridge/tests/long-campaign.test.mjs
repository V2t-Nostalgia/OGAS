import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readings } from '../js/views/observation-panel.js';
import { classifyExecution } from '../js/logic/execution.js';
import { createEventCenter, createToastQueue } from '../js/logic/notifications.js';

test('live confirmation replaces a visible warning and survives late history pages', () => {
  const center = createEventCenter(), queue = createToastQueue();
  const warning = { seq: 12, kind: 'execution_uncertain', severity: 'warning', refs: { request_id: 'x' } };
  const confirmed = { ...warning, seq: 14, kind: 'execution_finished', phase: 'verified', verification_tier: 'live_read' };
  center.ingest({ events: [warning] });
  queue.offer(warning);
  assert.equal(queue.tick(100).shown.length, 1);
  center.ingest({ events: [confirmed] }, id => queue.resolve(id));
  assert.equal(queue.visible().length, 0);
  assert.deepEqual(center.ingest({ events: [warning, confirmed] }), []);
  assert.deepEqual(center.list(), [confirmed]);
  assert.equal(classifyExecution(center.get(14)).labelKey, 'execution.receipt.confirmed_by_live_read');
  const next = { ...warning, seq: 15, refs: { request_id: 'y' } };
  assert.deepEqual(center.ingest({events: [next, { ...confirmed, seq: 16, refs: next.refs }]}).map(e => e.seq), [16]);
  assert.equal(center.list().length, 2);
});

for (const locale of ['en', 'zh-CN']) test(locale + ' distinguishes occupied colonies, missing fleets and unavailable routes', async () => {
  const catalog = (await import('../js/locales/' + locale + '.js')).default;
  const t = key => { assert.ok(catalog[key], key); return catalog[key]; };
  const colony = {colony_id: 66, occupied: true, controller_id: 0, owner_id: 12};
  const [occupied] = readings(t,'observe_empire',{colonies:[colony]});
  assert.ok(occupied.body.includes(t('obs.controller') + ' #0'));
  assert.deepEqual(readings(t,'observe_empire',{colonies:[{...colony,occupied:false}]}), []);
  const [mia] = readings(t, 'observe', {fleets:[{mia:true,fleet_id:5,coordinate:null,return_date:'2293.04.02'}]});
  assert.ok(mia.body.includes('2293.04.02'));
  const [route] = readings(t,'route',{status:'capability_gap',movement_checks:[
    {tool:'check',arguments:{target:{fleet_id:5,destination_system_id:16}}}]});
  assert.equal(route.state, t('obs.routeUnknown'));
  assert.match(route.title, /#5.*#16/);
});
