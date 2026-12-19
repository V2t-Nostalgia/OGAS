import { isStation } from '../logic/galaxy.js';
import { h, mount } from '../core/dom.js';
import { consoleEl } from './ui.js';
import { createGalaxyMap } from './galaxymap.js';
import { routeThrough, arrowGeometry } from '../logic/military.js';

const kind = { patrol:'巡逻', guard:'驻防', escort:'护航', relief:'轮换维修', front:'画战线', advance:'作战方向' };
const state = { draft:'草案', active:'执行中', paused:'已暂停', cancelled:'已撤销', moving:'航行中', holding:'驻守',
  waiting:'等待现有命令结束', rendezvous:'等待护航目标出航道', gathering:'等待集结或增援', relief:'等待交接', repair:'维修', manual:'玩家调舰', failed:'命令未执行', arrived:'已到达', ready:'待命' };
const fresh = () => ({ kind:'patrol', fleet_ids:[], waypoints:[], reserve:[], locks:[], controller:'player' });
function blockedReason(plan) {
  const message=plan.blocked||'';
  if(message.endsWith('Autonomous domain action requires an explicit execution grant.')){
    const action=plan.history?.at(-1)?.action;
    return message.split('Autonomous domain')[0]+'请在执行授权中开启'+
      (action==='repair_fleet'?'舰队维修':'舰队移动')+'，再开始计划';
  }
  if(message==='Exact action not offered: fleet_move_validation_incomplete')return '上一段移动未通过校验，请预览航线后重新开始';
  return message;
}

export function createMilitaryPage(ctx) {
  const {store} = ctx;
  const left = consoleEl({ title:'舰队与计划', cls:'mil-order' });
  const right = consoleEl({ title:'行动', cls:'mil-inspector' });
  let draft = fresh(), undo = [], note = '', busy = false, advanced = false, preview, picking = 'waypoints';
  const get = () => store.get('military').data || {};
  let system=null, lastRender, pendingTransfer;
  const ships = () => (get().fleets || []).filter(f => f.ship_class === 'shipclass_military' && !isStation(f) && f.mobile !== false);
  const visible = () => get().fleets ?? (ctx.galaxy.dynamic?.fleets||[]).filter(f=>f.owner_country_id===ctx.identity.country_id);
  function progressState(id, progress) {
    if (progress.state === 'waiting') {
      const order = ships().find(f => String(f.fleet_id) === id)?.current_order_kind;
      if (order === 'repair_fleet_order') return ctx.t('obs.repair_fleet_order');
      if (order === 'upgrade_design_at_orbitable_fleet_order') return ctx.t('obs.upgrade_design_at_orbitable_fleet_order');
    }
    return state[progress.state] || '待命';
  }
  function positionSource(f) {
    const src=get().fact_sources?.[f.fleet_id]?.movement;
    if (src?.source==='native_runtime'||src?.source==='running_game') return '';
    const date=src?.game_date ?? (get().fleets ? get().runtime_observation?.saved_source?.game_date : ctx.galaxy.meta?.game_date);
    return date ? ctx.t('mil.location_saved_on',{date}) : ctx.t('mil.location_saved_unknown_date');
  }
  function locations(stations) {
    const groups=new Map();
    for(const f of visible()) {
      if(f.system_id!==system || isStation(f)!==stations)continue;
      const source=positionSource(f);
      if(!groups.has(source)) groups.set(source,[]);
      groups.get(source).push(fleetName(f));
    }
    return groups.size ? h('div',null,stations?ctx.t('map.stations'):name(system),
      [...groups].map(([source,names])=>h('div',null,names.join(', '),source?' · '+source:''))) : null;
  }
  const name = id => ctx.galaxy.system(id)?.name || '#'+id;
  const fleetName = f => f.name || '舰队 '+f.fleet_id;
  const groupNames = ids => ships().filter(f=>ids.includes(f.fleet_id)).map(fleetName).join('、');
  const active = () => get().fronts?.[draft.id];
  const btn = (label, fn, selected=false, disabled=false) => h('button',{type:'button',class:'btn small'+(selected?' primary':' ghost'),
    'aria-pressed':String(selected),disabled:disabled||busy,on:{click:fn}},label);
  const map = createGalaxyMap(ctx,{ onSelect:pick, onPick:pick, overlay:draw,
    selectBox:inside=>{
      if(busy)return;
      const ids=ships().filter(f=>inside(f.system_id)).map(f=>f.fleet_id);
      if(ids.length)set({fleet_ids:[...new Set([...draft.fleet_ids,...ids])]});
    },
    draggable:id=>!busy && draft.waypoints.includes(id),
    moveWaypoint:(from,to)=>set({waypoints:draft.waypoints.with(draft.waypoints.indexOf(from),to)}), ariaLabel:'军事计划星图' });
  const hint = h('div',{class:'front-hint'});
  const theatre = consoleEl({ title:'星图', cls:'mil-theatre flush open', body:h('div',{class:'mil-stage'},map.el,hint) });
  theatre.bodyEl.style.display='flex';
  const el = h('div',{class:'page',id:'page-military'},h('div',{class:'mil-grid fronts'},left,theatre,right));
  ctx.maps = {...ctx.maps,military:map};
  function set(changes) {
    pendingTransfer=null;undo.push(structuredClone(draft));
    draft = {...draft,...changes}; preview=null; note=''; render();
  }
  function toggle(field,id) {
    const ids=draft[field]||[];
    if(field==='fleet_ids' && ids.includes(id)){
      set({fleet_ids:ids.filter(x=>x!==id),origin:null,
        reserve:(draft.reserve||[]).filter(x=>x!==id),locks:(draft.locks||[]).filter(x=>x!==id)});
      return;
    }
    set({[field]:ids.includes(id)?ids.filter(i=>i!==id):[...ids,id]});
  }
  function pick(id) {
    if (id==null || busy) return;
    if (picking==='rally') { picking='waypoints'; set({rally:id}); return; }
    if (draft.kind==='escort') return;
    set({waypoints:['guard','relief'].includes(draft.kind)?[id]:[...draft.waypoints,id]});
  }
  function importOperation(record) {
    const p=record.plan;
    const ids=(p.groups||[]).flatMap(g=>[g.flagship_fleet_id,...(g.member_fleet_ids||[])]);
    select({...fresh(),kind:'advance',name:p.name,min_power:p.required_power||0,
      fleet_ids:ships().filter(f=>ids.includes(f.fleet_id)).map(f=>f.fleet_id),
      waypoints:p.attack_line?.length?p.attack_line:[p.start_system_id,p.endpoint_system_id]});
  }
  function select(plan) {
    pendingTransfer=null;draft=structuredClone(plan||fresh()); undo=[]; note=''; preview=null; picking='waypoints';
    if (draft.route?.length) map.focusSystems(draft.route);
    render();
  }
  function route() {
    const here=ships().find(f=>f.fleet_id===draft.fleet_ids[0])?.system_id;
    const start=draft.origin ?? here;
    if(['guard','relief','escort'].includes(draft.kind)){
      const goal=draft.kind==='escort'?(get().fleets||[]).find(f=>f.fleet_id===draft.escort_target)?.system_id:draft.waypoints.at(-1);
      if(goal==null)return [];
      return routeThrough(ctx.galaxy.adjacency,here==null?[goal]:[here,goal]);
    }
    const points=draft.kind==='patrol' && start!=null ? [start,...draft.waypoints] : draft.waypoints;
    if (draft.kind==='patrol' && draft.loop && points.length) points.push(points[0]);
    return routeThrough(ctx.galaxy.adjacency,points);
  }
  function draw(c,screen,{colors}) {
    function line(ids,color,width) {
      const pts=ids.map(id=>screen(id)).filter(Boolean);
      if (pts.length<2) return;
      const g=arrowGeometry(pts,{headLength:14,headWidth:12});
      if (!g) return;
      c.save(); c.strokeStyle=c.fillStyle=color; c.lineWidth=width; c.lineCap='round'; c.lineJoin='round';
      c.beginPath(); g.line.forEach((p,i)=>i?c.lineTo(p.x,p.y):c.moveTo(p.x,p.y)); c.stroke();
      c.beginPath(); g.head.forEach((p,i)=>i?c.lineTo(p.x,p.y):c.moveTo(p.x,p.y)); c.closePath(); c.fill(); c.restore();
    }
    for (const p of Object.values(get().fronts||{})) if (p.id!==draft.id && p.state==='active') line(p.route,colors.ink2,1.5);
    for (const edge of (preview||active())?.front_edges||[]) line(edge,colors.signal2,2);
    const path=preview?.route || route() || [];
    line(path,colors.signal,3);
    for(const p of Object.values(preview?.progress||{}))if(p.route)line(p.route,colors.signal2,2);
    if(!preview && draft.kind==='patrol'&&!draft.loop&&path.length>1) {
      c.save(); c.translate(0,5); line([...path].reverse(),colors.signal2,1.8); c.restore();
    }
    draft.waypoints.forEach((id,i)=>{const p=screen(id);if(!p)return;
      c.save();c.fillStyle=colors.signal;c.beginPath();c.arc(p.x,p.y,5,0,Math.PI*2);c.fill();c.fillText(i+1,p.x+7,p.y-7);c.restore();});
  }
  async function send(op,transfers=[]) {
    if(busy)return;
    const gate=ctx.can(['preview','save'].includes(op)?'platform':'live');
    if(gate?.ok===false){note=gate.reason;render();return;}
    if(op==='start' && draft.kind==='advance' && !(get().wars||[]).includes(draft.war_id)){
      note='选择与目标相符的当前战争';render();return;
    }
    if(['start','save','preview'].includes(op) && !ready()){
      note='检查舰队、目标与航道';render();return;
    }
    pendingTransfer=null; busy=true; note=''; render();
    try {
      const {history,progress,route,front_edges,bases,anchors,...fields}=draft;
      const res=await ctx.api.post('military/'+ctx.identity.country_id,{...fields,operation:'front',op,...(transfers.length?{transfers}:{})},{timeoutMs:60000});
      if(!res.ok){note=res.error?.message||'未能保存计划';return;}
      if(res.data.transfer){
        const {conflict:p,transfer:t}=res.data;
        note=(p.name||kind[p.kind])+' v'+p.revision+' → '+(draft.name||kind[draft.kind])+' · '+
          groupNames(t.fleet_ids);
        pendingTransfer=()=>send(op,[...transfers.filter(x=>x.id!==t.id),t]);
        return;
      }
      if(res.data.conflict){const p=res.data.conflict; note='舰队或版本冲突 · '+(p.name||kind[p.kind])+' v'+p.revision+' · 请从左侧重新打开';return;}
      if(op==='preview'){preview=res.data;return;}
      const data=get();
      if(op==='archive')delete data.fronts[draft.id];
      else (data.fronts??={})[res.data.id]=res.data;
      select(op==='archive'?null:res.data);ctx.data.refresh('military');
    } finally {busy=false;render();}
  }
  function ready(){
    const group=ships().filter(f=>draft.fleet_ids.includes(f.fleet_id));
    if(draft.id && active()?.revision!==draft.revision)return false;
    if(draft.min_power!=null && (!Number.isFinite(draft.min_power) || draft.min_power<0))return false;
    if(!group.length || group.length!==draft.fleet_ids.length || (draft.kind==='relief' && group.length<2)) return false;
    if(draft.kind==='escort')return (get().fleets||[]).some(f=>!isStation(f)&&f.fleet_id===draft.escort_target && !draft.fleet_ids.includes(f.fleet_id));
    return draft.waypoints.length && route()?.length && (draft.kind!=='patrol'||route().length>1);
  }
  function signature(){
    const data=get();
    return JSON.stringify([data.fleets,data.fronts,data.operations,data.wars,data.war_details,data.fact_sources,
      data.runtime_observation?.saved_source,ctx.galaxy.revision,ctx.galaxy.meta?.game_date,
      data.fleets?null:visible(),store.get('military').error,ctx.i18n?.locale]);
  }
  function refresh(){
    if(lastRender===signature())return;
    if(draft.id && active()?.revision!==draft.revision)note='计划已更新 · 从左侧重新打开';
    render();
  }
  function render() {
    lastRender=signature();
    const current=preview||(active()?.revision>=draft.revision?active():draft);
    const war=(get().war_details||[]).find(w=>draft.kind==='advance' && w.war_id===draft.war_id);
    const path=route();
    const group=ships().filter(f=>draft.fleet_ids.includes(f.fleet_id));
    const plans=Object.values(get().fronts||{});
    const checks=field=>group.map(f=>btn(fleetName(f),()=>toggle(field,f.fleet_id),draft[field]?.includes(f.fleet_id)));
    mount(left.bodyEl,h('div',{class:'front-pad tab-body'},btn('＋ 新计划',()=>{system=null;select();}),
      plans.map(p=>btn((p.name||kind[p.kind])+' · '+(p.fault?'受阻':state[p.state])+' · v'+p.revision,()=>select(p),p.id===draft.id)),
      system!=null?btn(name(system)+' ×',()=>{system=null;render();}):null,
      h('h3',null,'作战舰队'),h('small',null,'Shift 拖动星图框选舰队'),ships().filter(f=>system==null||f.system_id===system).map(f=>btn(fleetName(f)+' · '+name(f.system_id)+' · '+Math.round(f.power)+(f.needs_repair?' · 受损':'')+
        plans.filter(p=>(p.state==='active'||p.fault&&p.controller==='player')&&p.fleet_ids.includes(f.fleet_id)).map(p=>' · '+(p.name||kind[p.kind])).join('')+(positionSource(f)?' · '+positionSource(f):''),()=>{
        toggle('fleet_ids',f.fleet_id); if(f.system_id!=null)map.focusSystems([f.system_id]);
      },draft.fleet_ids.includes(f.fleet_id))),
      visible().filter(f=>!isStation(f) && (system==null||system===f.system_id) && !ships().includes(f)).map(f=>
        h('div',{class:'fleet-pick'},fleetName(f),' · ',name(f.system_id),' ',positionSource(f))),
      (get().operations||[]).length?h('details',null,h('summary',null,'旧行动记录'),get().operations.map(p=>btn('导入草案 · '+(p.name||p.operation_id),()=>importOperation(p)))):null));
    hint.textContent=!group.length?'选一支舰队':draft.kind==='escort'?'选择护航目标':picking==='rally'?'点选集结星系':
      !draft.waypoints.length?'点星系设置目的地':!path?'航道不连通':draft.kind==='patrol'?'巡逻 · '+(path.length-1)*(draft.loop?1:2)+' 段 / 圈':'已选 '+draft.waypoints.length+' 个星系';
    const valid=ready();
    const advancedPanel=h('details',{open:advanced,on:{toggle:e=>{advanced=e.target.open;}}},
      h('summary',null,'更多设置'),
      h('input',{placeholder:'计划名称',value:draft.name||'',on:{input:e=>{draft.name=e.target.value;}}}),
      btn('集结点 '+(draft.rally!=null?name(draft.rally):''),()=>{picking='rally';render();}),
      draft.kind==='patrol'?btn('闭环巡航',()=>set({loop:!draft.loop}),draft.loop):null,
      h('label',null,'最低战力 ',h('input',{type:'number',min:0,value:draft.min_power||0,on:{input:e=>{draft.min_power=Number(e.target.value);}}})),
      draft.kind==='advance'?h('select',{on:{change:e=>set({goal:e.target.value})}},
        ['守住入口','夺取星基','掩护登陆'].map(g=>h('option',{value:g,selected:draft.goal===g},g))):null,
      h('p',null,'预备队'),checks('reserve'),h('p',null,'玩家锁定'),checks('locks'),
      h('p',null,'执行者'),btn('玩家',()=>set({controller:'player'}),draft.controller==='player'),
      btn('军事部',()=>set({controller:'military'}),draft.controller==='military'),
      draft.id?btn('交接',()=>send('handover')):null);
    mount(right.bodyEl,h('div',{class:'front-pad'},
      system!=null?[locations(false),locations(true)]:null,
      store.get('military').error?h('p',{role:'status'},store.get('military').error.message):null,
      h('div',{class:'front-buttons'},Object.entries(kind).map(([id,title])=>btn(title,()=>{
        if(id===draft.kind)return;
        set({kind:id,locked_edges:[],waypoints:id==='escort'?[]:['guard','relief'].includes(id)?draft.waypoints.slice(-1):draft.waypoints});
      },draft.kind===id))),
      draft.kind==='escort'?h('select',{on:{change:e=>set({escort_target:e.target.value===''?null:Number(e.target.value)})}},
        h('option',{value:''},'选择目标舰队'),(get().fleets||[]).filter(f=>!isStation(f)&&!draft.fleet_ids.includes(f.fleet_id)).map(f=>h('option',{value:f.fleet_id,selected:draft.escort_target===f.fleet_id},fleetName(f)))):null,
      draft.kind==='advance'?h('select',{on:{change:e=>set({war_id:e.target.value===''?null:Number(e.target.value)})}},h('option',{value:''},'选择战争'),
        (get().wars||[]).map(w=>h('option',{value:w,selected:draft.war_id===w},'战争 '+w))):null,
      war?h('p',null,war.start_date,' · ',war.side==='attacker'?'进攻方':'防守方',' · ',
        war[war.side+'s'].goal||'战争目标未公开',' · 对方 ',
        war[war.side==='attacker'?'defenders':'attackers'].countries.map(i=>'#'+i).join('、')):null,
      draft.waypoints.length?h('small',null,'拖动星图上的编号改线'):null,
      draft.waypoints.map((id,i)=>btn((i+1)+' · '+name(id)+'  ×',()=>set({waypoints:draft.waypoints.filter((_,j)=>j!==i)}))),
      h('div',{class:'front-buttons'},btn('撤销编辑',()=>{draft=undo.pop();preview=null;pendingTransfer=null;note="";render();},false,!undo.length),
        btn('预览',()=>send('preview'),false,!valid),btn('保存',()=>send('save'),false,!valid),
        btn(current.state==='active'?'暂停':'开始',()=>send(current.state==='active'?'pause':'start'),true,!valid&&current.state!=='active')),
      note||current.blocked?h('p',{role:'status'},note||blockedReason(current)):null,
      current.fault&&current.controller==='player'?h('small',null,'舰队已保留 · 重新开始、移交或撤销计划'):null,
      pendingTransfer?btn('调入并更新双方计划',pendingTransfer):null,
      Object.entries(preview?.nearby_bases||{}).map(([id,path])=>
        h('small',null,name(Number(id))+' 附近星基 · '+name(path.at(-1))+' · '+(path.length-1)+' 跳')),
      preview?.next?.map(([fid,a,to])=>{
        const eta=preview.navigation?.[fid];
        return h('div',null,'#'+fid+' → '+(to==null?'维修':name(to)),
          eta?.arrival?(eta.source==='measured'?' · 按实测航速约 ':' · 预计 ')+eta.arrival+' 到达':eta?.reason?' · '+eta.reason:'');
      }),
      current.uncovered?.length?h('p',null,'待增援 · '+current.uncovered.map(name).join('、')):null,
      current.cycle_days?h('p',null,'实测每圈 '+current.cycle_days+' 天'):null,
      draft.kind==='front'?(current.front_edges||[]).map(edge=>btn(name(edge[0])+' ← '+name(edge[1]),()=>{
        const locks=draft.locked_edges||[];const has=e=>String(e)===String(edge);
        set({locked_edges:locks.some(has)?locks.filter(e=>!has(e)):[...locks,edge]});
      },draft.locked_edges?.some(e=>String(e)===String(edge)))):null,
      Object.entries(current.progress||{}).map(([id,p])=>h('div',null,'#'+id+' · '+progressState(id,p),p.dest!=null?' → '+name(p.dest):'',p.arrival?' · 预计 '+p.arrival:'',p.circuits?' · '+p.circuits+' 圈':'',current.blocked?'':p.receipt?.error||'')),
      advancedPanel,
      draft.id?h('div',{class:'front-buttons'},btn('复制',()=>select({...draft,id:null,revision:0,state:'draft',progress:{},history:[]})),
        ['draft','cancelled'].includes(current.state)?btn('归档',()=>send('archive')):btn('撤销计划',()=>send('cancel'))):null,
      current.history?.length?h('details',null,h('summary',null,'命令与回执'),[...current.history].reverse().map(r=>{
        const seen=r.observed;
        return h('p',null,r.date,' · ',r.actor||(r.fleet_id!=null?'#'+r.fleet_id:'计划'),' · ',
          r.op==='blocked'?'受阻':r.op||r.action,r.target!=null&&r.action?' → '+name(r.target):'',
          seen?' · '+seen.date+' '+(seen.outcome==='repaired'?'已修复于':'已抵达')+name(seen.system_id):
            r.accepted?' · 已受理':'',' ',r.error||r.run_id||'');
      })):null));
    map.redraw();
  }
  const unsubs=['military','galaxy'].map(k=>store.on(k,refresh));
  render();
  return {el,onShow(params){ctx.data.refresh('military');if(params?.[0]==='system'){system=Number(params[1]);map.focusSystems([system]);render();}else refresh();},
    destroy(){unsubs.forEach(fn=>fn());map.destroy();}};
}
