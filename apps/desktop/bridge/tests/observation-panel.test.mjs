import test from 'node:test';
import assert from 'node:assert/strict';
import { readings } from '../js/views/observation-panel.js';
import { createI18n } from '../js/core/i18n.js';
import zh from '../js/locales/zh-CN.js';
import en from '../js/locales/en.js';

const {t} = createI18n({locale:'zh-CN',catalogs:{'zh-CN':zh,en}});
const report = (kind, details) => readings(t, 'inspect_domain_situation_log', {rows:[{kind,details}]})[0];

test('shipyard separates the queue from uncertain, absent and uniquely observed launches', () => {
  const ship = {item_id:0, ship_size:'colonizer', progress:0, progress_needed:360, queue_status:'waiting'};
  const queued = report('shipyard_build_queue',{system_id:0,pending_items:[ship]});
  assert.match(queued.title,/星系 #0.*殖民船/);
  assert.match(queued.body,/订单 #0.*0 \/ 360/);
  assert.equal(queued.state,'排队中');
  for (const [stage,state] of [['launch_observed','已观测到下水'],['left_queue','已离队，未确认下水'],['ambiguous','多笔候选，归属未定']])
    assert.equal(report('shipyard_departure',{...ship,stage}).state,state);
});

test('revolt estimates only appear when supplied, including zero', () => {
  const show = n => readings(t,'work_stack',{items:[{event_name:'planetary_revolt',
    detail:JSON.stringify({planet_id:687,estimated_months_at_last_rate:n})}]})[0];
  assert.match(show(1).state,/约 1 个月/);
  assert.match(show(0).state,/约 0 个月/);
  assert.doesNotMatch(JSON.stringify(show()),/个月/);
  assert.equal(report('set_situation_approach',{target:{},eligible:false}).body,'不可选');
});

test('a combat report distinguishes a missing ship, a surviving ship and negative hull', () => {
  const [battle] = readings(t,'run_python',{event_update:{new_work:[{name:'civilian_missing_after_battle',
    detail:JSON.stringify({fleet_id:3,hitpoints:{1:-15},missing_ship_ids:[1],current_fleets:{2:0}})}]}});
  assert.match(battle.body,/失联舰船 #1.*#2 → #0.*负船体值/);
  assert.equal(battle.tone,'danger');
});

test('diplomacy separates assignment and staffing, border directions, laws and favors', () => {
  const rows = readings(t,'observe_empire',{spy_networks:[{posted_envoy_ids:[4],staffed:false}],
    contacts:[{closed_to_them:true,closed_to_us:null}],federations:[{laws:{a:1},proposed_law_votes:{a:2}}],
    resolutions:[{favors:[{country_id:2,available:0,borrowed:1}]}]});
  assert.equal(rows[0].state,'负责人空缺');
  assert.deepEqual(rows.slice(1,3).map(r=>r.state),['现行法律','待决法律与表决']);
  assert.match(rows[3].body,/可用 0.*已借 1/);
  assert.equal(rows[4].body,'我方向对方关闭边境');
});

test('the top bar uses its own date and both catalogs name all alerts', () => {
  for (const c of [zh,en]) assert.equal(Object.keys(c).filter(k=>k.startsWith('obs.alert_')).length,74);
  const [bar]=readings(t,'etc__inspect_player_topbar',{schema:'ogas.player_topbar.v1',game_date:'2234.08.02',
    snapshot_id:null,alerts:['alert_site_event']});
  assert.equal(bar.state,'2234.08.02');
  assert.match(bar.body,/考古遗址事件/);
});

test('records without specialized views keep the original result', () => {
  assert.deepEqual(readings(t,'run_python',{result:'ok'}),[]);
  assert.deepEqual(readings(t,'work_stack',{items:['active']}),[]);
  assert.equal(readings(t,'cabinet_order',[{id:1,to:'economy',latest:{text:'repair'},state:'partial'}])[0].state,'部分完成');
});
