import { test } from 'node:test';
import assert from 'node:assert/strict';
import { installDom, domStats, ElementShim } from './helpers/dom-shim.mjs';
import { createGalaxyCache } from '../js/logic/galaxy.js';
import { createI18n } from '../js/core/i18n.js';
import en from '../js/locales/en.js';

installDom();
const replaceChildren = ElementShim.prototype.replaceChildren;
ElementShim.prototype.replaceChildren = function (...nodes) {
  return replaceChildren.call(this, ...nodes.map((node) => node instanceof Node ? node : document.createTextNode(String(node))));
};
globalThis.window = { devicePixelRatio: 1 };
globalThis.ResizeObserver = class {
  constructor(cb) { this.cb = cb; }
  observe() { this.cb(); }
  disconnect() {}
};
// Track focus in this test only; the shared shim deliberately does not emulate it.
ElementShim.prototype.focus = function () { document.activeElement = this; };
const { createMilitaryPage } = await import('../js/views/military.js');

function setup() {
  const i18n = createI18n({ catalogs: { en }, locale: 'en' });
  const listeners = new Map(), posts = [];
  const military = { operations: [], groups: [
    { group_id: 'g1', name: 'First group', role: 'ASSAULT', flagship_fleet_id: 90, member_fleet_ids: [] },
    { group_id: 'g2', name: 'Second group', role: 'FOLLOW_ON', flagship_fleet_id: 91, member_fleet_ids: [] },
  ] };
  const galaxy = createGalaxyCache();
  const geometry = { systems: [0, 1, 2, 3, 4, 5, 6, 9].map((id) => ({ id, name: `System ${id}`, x: id * 20, y: id % 2 * 30 })), hyperlanes: [[0, 1], [1, 2], [2, 3], [3, 4], [2, 5], [5, 4], [3, 6]] };
  const dynamic = { systems: [], countries: [], fleets: [10, 11, 12, 90, 91].map((id) => ({ fleet_id: id, name: `Fleet ${id}`, system_id: 1, power: id * 100, owner_country_id: 3, kind: 'military', ship_class: 'shipclass_military' })) };
  military.fleets = dynamic.fleets;
  galaxy.ingest({ geometry_key: 'T324', geometry, dynamic });
  const slices = { military: { data: military }, overview: { data: {} }, galaxy: { revision: 1 }, link: { state: 'live' } };
  let gate = { ok: true };
  const ctx = {
    i18n, t: i18n.t, identity: { country_id: 3 }, galaxy,
    sound: { play() {} }, prefs: { get: () => ({ developer: { enabled: false } }) },
    can: () => gate, data: { refresh() {} },
    api: { async post(path, payload) { posts.push({ path, payload: structuredClone(payload) }); return { ok: false, error: { message: 'T324 backend refused' } }; } },
    store: {
      get: (key) => slices[key] || {},
      on(key, fn) { if (!listeners.has(key)) listeners.set(key, new Set()); listeners.get(key).add(fn); return () => listeners.get(key).delete(fn); },
      emit(key) { for (const fn of [...listeners.get(key) || []]) fn(); },
    },
  };
  const page = createMilitaryPage(ctx);
  const inspector = () => page.el.querySelector('.mil-inspector .console-body');
  const step = (n) => inspector().querySelectorAll('.step').find((el) => el.getAttribute('data-n') === String(n));
  const button = (key, root = page.el) => {
    const el = root.querySelectorAll('button').find((b) => b.textContent === ctx.t(key) || (b.getAttribute('role') === 'tab' && b.firstChild.textContent === ctx.t(key)));
    assert.ok(el, `button ${key} exists`); return el;
  };
  const click = async (el) => { assert.ok(el); for (const fn of el.listeners.get('click') || []) await fn({ target: el, currentTarget: el, preventDefault() {} }); };
  const input = (el, value, event = 'input') => { assert.ok(el); el.value = value; el.dispatch(event); };
  const pick = (id) => {
    const point = ctx.maps.military.screenPoint(id); assert.ok(point, `map point ${id}`);
    const ev = { button: 0, pointerId: 1, clientX: point.x, clientY: point.y, target: { closest: () => null } };
    ctx.maps.military.el.dispatch('pointerdown', ev); ctx.maps.military.el.dispatch('pointerup', ev);
  };
  const start = () => click(button('mil.new_operation'));
  const finishRoute = () => { pick(1); pick(4); };
  const fill = (name = 'Current operation', power = '2300') => { input(step(1).querySelector('input'), name); input(step(6).querySelector('input'), power); };
  const quiet = () => {
    for (let i = 0; i < 4; i++) {
      slices.military.data = structuredClone({ ...military, observed_at: `tick-${i}` });
      for (const key of ['military', 'galaxy', 'overview', 'link']) ctx.store.emit(key);
    }
  };
  return { ctx, page, inspector, step, button, click, input, pick, start, finishRoute, fill, quiet, military, slices, posts, geometry, dynamic, setGate: (g) => { gate = g; } };
}

// Plan controls replaced the operation wizard. Check the rendered controls, map
// events and request bodies together, including polls that race with edits.
function fixture(t) {
  const s=setup();
  t.after(()=>s.page.destroy());
  s.find=(prefix,root=s.page.el)=>root.querySelectorAll('button').find(b=>b.textContent.startsWith(prefix));
  s.hit=(prefix,root)=>s.click(s.find(prefix,root));
  s.select=async()=>{await s.hit('Fleet 10');s.pick(2);};
  s.install=(changes={})=>{
    const plan={id:'A',revision:2,name:'Alpha',controller:'player',state:'active',kind:'guard',
      fleet_ids:[10],waypoints:[2],history:[],progress:{},...changes};
    s.military.fronts={A:plan}; s.ctx.store.emit('military');
    return plan;
  };
  s.sent=()=>{assert.equal(s.posts.length,1);assert.equal(s.posts[0].path,'military/3');
    assert.equal(s.posts[0].payload.operation,'front');return s.posts[0].payload;};
  return s;
}
for (const [title,kind] of Object.entries({'巡逻':'patrol','驻防':'guard','护航':'escort','轮换维修':'relief','画战线':'front','作战方向':'advance'})){
  test('map and group submit '+kind,async t=>{
    const s=fixture(t);s.military.wars=[0];
    await s.hit('Fleet 10');await s.hit(title);
    if(kind==='relief')await s.hit('Fleet 11');
    if(kind==='escort')s.input(s.inspector().querySelector('select'),'11','change');
    else s.pick(0);
    if(kind==='advance')s.input(s.inspector().querySelector('select'),'0','change');
    await s.hit('开始');
    const p=s.sent();assert.equal(p.kind,kind);assert.equal(p.op,'start');
    assert.deepEqual(p.fleet_ids,kind==='relief'?[10,11]:[10]);
    if(kind==='escort')assert.equal(p.escort_target,11);else assert.deepEqual(p.waypoints,[0]);
    if(kind==='advance')assert.equal(p.war_id,0);
  });
}
for (const [button,op,stage] of [['暂停','pause','active'],['开始','start','paused'],['保存','save','active'],
  ['预览','preview','draft'],['交接','handover','active'],['撤销计划','cancel','active'],['归档','archive','cancelled']]){
  test('selected revision and payload '+op,async t=>{
    const s=fixture(t);s.install({state:stage});await s.hit('Alpha');
    if(op==='handover')await s.hit('军事部');
    if(op==='save'){s.pick(0);s.input(s.inspector().querySelector('input'),'Revised');}
    s.quiet();await s.hit(button);
    const p=s.sent();assert.equal(p.id,'A');assert.equal(p.revision,2);assert.equal(p.op,op);
    assert.ok(!('history' in p) && !('progress' in p));
    if(op==='handover')assert.equal(p.controller,'military');
    if(op==='save'){assert.equal(p.name,'Revised');assert.deepEqual(p.waypoints,[0]);}
  });
}
for(const reason of ['gone','stationary','wrong-class','unknown','empty','unavailable','immobile']){
  test('latest fleet evidence blocks '+reason,async t=>{
    const s=fixture(t);await s.select();const start=s.find('开始');
    const f=s.military.fleets[0];
    if(reason==='gone')s.military.fleets=s.military.fleets.slice(1);
    if(reason==='stationary')f.stationary_installation=true;
    if(reason==='wrong-class')f.ship_class='shipclass_research_station';
    if(reason==='unknown')delete f.ship_class;
    if(reason==='empty')s.military.fleets=[];
    if(reason==='unavailable')s.military.fleets=null;
    if(reason==='immobile')f.mobile=false;
    await s.click(start);assert.equal(s.posts.length,0);
    assert.ok(!s.find('Fleet 10'));
  });
}
for(const blocker of ['link','deleted','changed','invalid power','peace','disconnected','no relief','no escort']){
  test('input rechecked at click '+blocker,async t=>{
    const s=fixture(t);s.install({state:'draft'});await s.hit('Alpha');
    const start=s.find('开始');
    if(blocker==='link')s.setGate({ok:false,reason:'locked'});
    if(blocker==='deleted')delete s.military.fronts.A;
    if(blocker==='changed')s.military.fronts.A.revision++;
    if(blocker==='invalid power')s.input(s.inspector().querySelectorAll('input')[1],'-5');
    if(blocker==='peace')await s.hit('作战方向');
    if(blocker==='disconnected'){await s.hit('巡逻');s.pick(9);}
    if(blocker==='no relief')await s.hit('轮换维修');
    if(blocker==='no escort')await s.hit('护航');
    await s.click(start);assert.equal(s.posts.length,0);
  });
}
test('blocked guard explains the failed leg and keeps player control',async t=>{
  const s=fixture(t);
  s.install({state:'paused',fault:true,waypoints:[4],blocked:'舰队 #10 · 下一跳没有直连航道',
    history:[{op:'blocked',date:'2241.03.10',fleet_id:10,target:2,action:'move_fleet',error:'failed hop'}]});
  await s.hit('Alpha · 受阻');
  assert.match(s.page.el.textContent,/舰队已保留/);
  assert.match(s.page.el.textContent,/下一跳没有直连航道/);
  assert.match(s.page.el.textContent,/failed hop/);
  await s.hit('开始');
  assert.deepEqual(s.sent().waypoints,[4]);
});

test('message distinguishes command receipt from observed repair and arrival',async t=>{
  const s=fixture(t);
  s.install({history:[
    {date:'2241.04.01',fleet_id:10,action:'repair_fleet',accepted:true,verified:false,
      observed:{outcome:'repaired',system_id:0,date:'2241.06.01'}},
    {date:'2241.06.01',fleet_id:10,action:'move_fleet',target:1,accepted:true,verified:true,
      observed:{outcome:'arrived',system_id:1,date:'2241.07.01'}},
  ]});
  await s.hit('Alpha');
  assert.match(s.page.el.textContent,/2241.06.01 已修复于System 0/);
  assert.match(s.page.el.textContent,/2241.07.01 已抵达System 1/);
});

test('guard cannot start across a disconnected map',async t=>{
  const s=fixture(t);
  await s.hit('Fleet 10'); await s.hit('驻防'); s.pick(9);
  assert.equal(s.find('开始').disabled,true);
  assert.match(s.page.el.textContent,/航道不连通/);
});

test('quiet polls preserve typed name, focus, power and selected fleets',async t=>{
  const s=fixture(t);await s.select();await s.hit('Fleet 11');
  const [input,power]=s.inspector().querySelectorAll('input');s.input(input,'Gamma');s.input(power,'1500');input.focus();
  s.quiet();s.page.onShow([]);
  assert.equal(s.inspector().querySelector('input'),input);assert.equal(document.activeElement,input);
  await s.hit('保存');const p=s.sent();assert.equal(p.name,'Gamma');assert.equal(p.min_power,1500);
  assert.deepEqual(p.fleet_ids,[10,11]);
});
test('routes support waypoint removal, undo and closed circuits',async t=>{
  const s=fixture(t);await s.select();s.pick(4);await s.hit('1 · System 2');await s.hit('撤销编辑');await s.hit('闭环巡航');
  await s.hit('预览');assert.deepEqual(s.sent().waypoints,[2,4]);assert.equal(s.sent().loop,true);
});
test('reserve and human lock cannot refer to removed ships',async t=>{
  const s=fixture(t);await s.select();await s.hit('Fleet 11');
  const controls=s.inspector().querySelectorAll('button').filter(el=>el.textContent==='Fleet 11');
  assert.equal(controls.length,2);await s.click(controls[0]);await s.hit('Fleet 11');await s.hit('保存');
  assert.deepEqual(s.sent().fleet_ids,[10]);assert.deepEqual(s.sent().reserve,[]);assert.deepEqual(s.sent().locks,[]);
});
test('system-zero rally stays selected through a real poll',async t=>{
  const s=fixture(t);await s.select();await s.hit('集结点');s.pick(0);s.military.fleets[0].power++;s.ctx.store.emit('military');
  await s.hit('保存');assert.equal(s.sent().rally,0);
});
test('copy detaches id, revision and commands',async t=>{
  const s=fixture(t);s.install({history:[{action:'move_fleet',run_id:'receipt'}]});await s.hit('Alpha');await s.hit('复制');await s.hit('保存');
  assert.equal(s.sent().id,null);assert.equal(s.sent().revision,0);assert.ok(!JSON.stringify(s.sent()).includes('receipt'));
});
test('command-only poll refreshes progress and receipt',async t=>{
  const s=fixture(t);const p=s.install();await s.hit('Alpha');
  p.history.push({date:'2201.06.12',fleet_id:10,action:'move_fleet',run_id:'confirmed-10',verified:true});
  p.progress[10]={state:'moving',dest:0};s.ctx.store.emit('military');
  assert.match(s.inspector().textContent,/confirmed-10/);assert.match(s.inspector().textContent,/System 0/);
});
test('draft import copies fleet assignment and route without sending',async t=>{
  const s=fixture(t);s.military.operations=[{name:'Old',plan:{name:'Old',groups:[s.military.groups[0]],attack_line:[1,2,3],required_power:180}}];
  s.ctx.store.emit('military');await s.hit('导入草案');assert.equal(s.posts.length,0);await s.hit('保存');
  assert.deepEqual(s.sent().fleet_ids,[90]);assert.deepEqual(s.sent().waypoints,[1,2,3]);assert.equal(s.sent().min_power,180);
});
test('repeated submit during in-flight refresh sends once',async t=>{
  const s=fixture(t);await s.select();let release;
  s.ctx.api.post=(path,payload)=>{s.posts.push({path,payload});return new Promise(resolve=>{release=resolve;});};
  const first=s.hit('开始');s.quiet();await s.hit('开始');s.pick(3);
  release({ok:false,error:{message:'lost access'}});await first;
  assert.deepEqual(s.sent().waypoints,[2]);assert.match(s.inspector().textContent,/lost access/);
});
test('conflict identifies competing plan and retains typed name',async t=>{
  const s=fixture(t);await s.select();s.input(s.inspector().querySelector('input'),'Draft');
  s.ctx.api.post=async()=>({ok:true,data:{conflict:{name:'Delta',revision:7}}});
  await s.hit('保存');assert.match(s.inspector().textContent,/Delta.*v7/);
  assert.equal(s.inspector().querySelector('input').value,'Draft');
});

test('Shift selection groups fleets in the rectangle without adding a waypoint',async t=>{
  const s=fixture(t);
  const map=s.ctx.maps.military, pos=map.screenPoint(1);
  const e={button:0,shiftKey:true,pointerId:2,target:{closest:()=>null}};
  map.el.dispatch('pointerdown',{...e,clientX:pos.x-8,clientY:pos.y-8});
  for(const event of ['pointermove','pointerup'])map.el.dispatch(event,{...e,clientX:pos.x+8,clientY:pos.y+8});
  s.pick(2);await s.hit('开始');
  const sent=s.sent();
  assert.deepEqual(sent.fleet_ids,[10,11,12,90,91]);
  assert.deepEqual(sent.waypoints,[2]);
});
test('player reviews both plans before transferring a fleet, then can pause immediately',async t=>{
  const s=fixture(t);s.install();await s.select();
  const calls=[],transfer={id:'A',revision:2,fleet_ids:[10]};
  s.ctx.api.post=async(path,p)=>{
    calls.push(p);
    return {ok:true,data:calls.length===1?{conflict:s.military.fronts.A,transfer}:
      {...p,id:'B',state:'active',revision:1,progress:{},history:[]}};
  };
  await s.hit('开始');assert.match(s.inspector().textContent,/Alpha v2.*Fleet 10/);
  await s.hit('调入');assert.deepEqual(calls[1].transfers,[transfer]);
  await s.hit('暂停');assert.equal(calls[2].id,'B');assert.equal(calls[2].revision,1);
});
