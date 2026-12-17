"use strict";
const assert = require("node:assert/strict");
const path = require("node:path");

async function settleView(page) {
  await page.locator('#viewport > :not([hidden])').evaluate(async el => {
    await Promise.all(el.getAnimations({ subtree: true })
      .filter(a => a.effect?.getTiming().iterations !== Infinity)
      .map(a => a.finished.catch(() => {})));
  });
}

// Uses the test-owned real backend and local Galaxy Meeting only. No models,
// Native endpoint, game connection or game-action dispatch is configured.
async function verifyBackendHandoff(page, report) {
  const request = (route, body) => page.evaluate(({ route, body }) => window.ogasDesktop.backend.request({
    path: `/api/platform/${route}`, method: body ? 'POST' : 'GET', ...(body ? { body } : {}),
  }), { route, body });
  const zh = report.locale === 'zh-CN';
  const ok = r => { assert.equal(r.ok, true, JSON.stringify(r.error)); return r.data; };
  const health = ok(await request('empires/0/health'));
  assert.deepEqual(Object.keys(health.roles).sort(), ['diplomacy', 'economy', 'military', 'supreme_leader']);
  const research = ok(await request('bridge/overview')).research.fields;
  assert.deepEqual(research.map(f => f.slot_status), ['selected', 'empty', 'empty']);
  assert.equal(research[2].queue_reason, 'queue_block_absent');
  assert.equal(research[0].current.progress_points, 0);
  assert.equal(research[0].selection_started_at, null);
  assert.equal(research[0].stored_research_points, 42);
  await page.evaluate(() => { location.hash = '#/overview'; });
  await page.waitForSelector('#page-overview .research-row');
  const researchText = await page.locator('.research-row').allTextContents();
  assert.ok(researchText[0].includes(zh ? '进度：0 原始点数' : 'Progress: 0 raw points'));
  assert.ok(researchText[1].includes(zh ? '明确空闲' : 'Idle'));
  assert.ok(researchText[2].includes(zh ? '明确空闲' : 'Idle'));
  assert.ok(!researchText.join('').includes('%'));
  report.checks.push('4.5.4 parsed fixture: selected zero, explicit idle, omitted empty queue, independent reserve, no inferred start/ETA/percentage');
  for (const role of ['coordinator', 'research']) {
    const rejected = await request('empires/0/config', { roles: { [role]: { model: { model: 'obsolete' } } } });
    assert.equal(rejected.ok, false);
    report.checks.push(`retired ${role} config explicitly rejected by real backend`);
  }
  await page.evaluate(() => { location.hash = '#/command/coordinator'; });
  await page.waitForFunction(() => {
    const text = document.querySelector('#page-command .messages')?.textContent || '';
    return text.includes('cannot be addressed') || text.includes('无法直接与此部门交谈');
  });
  await page.locator('.dept-btn').filter({ hasText: zh ? '经济与内政' : 'Economy' }).click();
  await page.waitForFunction(() => {
    const text = document.querySelector('#page-command .messages')?.textContent || '';
    return !text.includes('cannot be addressed') && !text.includes('无法直接与此部门交谈');
  });
  report.checks.push('obsolete role route shows the invalid-role error, never a migration gate; explicit Economy selection clears it');
  await page.evaluate(() => { location.hash = '#/command/diplomacy'; });
  await page.waitForFunction(() => document.querySelector('#page-command')?.textContent.includes('SYNTHETIC: scheduled diplomatic discussion'));
  const plans = ok(await request('empires/0/plans'));
  assert.equal(plans.plans.find(p => p.plan_id === 'synthetic-diplomacy-plan').role, 'diplomacy');
  const events = ok(await request('events')).events;
  const hold = events.find(e => e.kind === 'diplomacy_trigger_planning_hold');
  assert.equal(hold.requires_attention, true);
  assert.equal(hold.refs.trigger_id, 'synthetic-trigger');
  await settleView(page);
  await page.screenshot({ path: path.join(report.output, 'scheduled-diplomacy-plan.png'), fullPage: true });
  await page.evaluate(() => { location.hash = '#/settings/empires'; });
  await page.waitForFunction(() => document.querySelectorAll('.role-card').length === 4);
  assert.deepEqual(await page.locator('.role-card h4').allTextContents(), zh ? ['最高领袖', '经济与内政', '外交', '军事'] : ['Supreme Leader', 'Economy & Domestic', 'Diplomacy', 'Military']);
  await settleView(page);
  await page.screenshot({ path: path.join(report.output, 'four-role-model-config.png'), fullPage: true });
  report.checks.push('real persistent synthetic PlanBook future task, planning hold notification and four-role model settings');

  ok(await request('empire_selection', { manage_player: false, ai_country_ids: [1, 2] }));
  await page.evaluate(() => window.__ogasBridge.data.refresh('overview'));
  await page.waitForFunction(() => window.__ogasBridge.store.get('overview').data?.diplomacy.available);
  // Since the process-wide multiplayer lock (handoff 2026-11-15) every OGAS diplomacy mutation,
  // including configuring the Galaxy Meeting session on first access, needs a fresh native guard
  // check. This smoke has no native endpoint by design (see the header), so the correct behaviour
  // here is a refusal. The authorized political-record, document and meeting flows run through
  // real HTTP with the synthetic guard provider in src/iag/platform/tests/test_bridge.py.
  const refused = await request('diplomacy/0');
  assert.equal(refused.ok, false, 'Galaxy Meeting must be refused without native authority');
  assert.match(refused.error.message, /Process guard denied diplomacy mutation/);
  const source = { kind: 'operator_record', reference: 'bridge-smoke-denied' };
  assert.equal((await request('diplomacy/0', { action: 'commitment_record', counterparty_ids: ['1'], text: 'denied', provenance: source })).ok, false);
  assert.equal((await request('diplomacy/0', { action: 'meeting_request', recipients: ['1'], content: 'denied', urgency: 2 })).ok, false);
  assert.equal((await request('diplomacy/1')).ok, false, 'desktop must not impersonate peer');
  await page.evaluate(() => { location.hash = '#/diplomacy/politics'; });
  await page.waitForFunction(() => window.__ogasBridge.store.get('diplomacy').error);
  assert.ok((await page.locator('#page-diplomacy').innerText()).includes('Process guard denied diplomacy mutation'), 'the refusal is shown verbatim');
  await settleView(page);
  await page.screenshot({ path: path.join(report.output, 'diplomacy-refused-without-native.png'), fullPage: true });
  report.checks.push('without native authority Galaxy Meeting access and political mutations are refused by the process guard; Bridge shows the refusal');
  assert.equal((await request('status')).data.session.write_allowed, false);
  const executions = ok(await request('bridge/executions')).executions;
  assert.equal(executions.length, 3);
  assert.ok(executions.every(e => e.request_id.startsWith('domain-synthetic-ui-') && e.receipt.evidence.fixture));
  assert.ok(executions.every(e => e.native_effect_verified === false));
  assert.equal(executions.find(e => e.raw_state === 'confirmed_domain_state').verification_tier, 'domain_state');
  report.checks.push('only three labeled synthetic display receipts; no actual model job or Native execution');
  await page.evaluate(() => { location.hash = '#/command/diplomacy'; });
  await page.getByRole('tab', { name: zh ? '日程' : 'Schedule', exact: true }).click();
  assert.ok((await page.locator('.timeline').innerText()).includes('2231.05.01'));
  await page.getByRole('tab', { name: new RegExp(zh ? '^证据' : '^Evidence') }).click();
  await page.waitForFunction(() => document.querySelectorAll('.exec-row').length === 3);
  const receiptText = (await page.locator('.exec-row').allTextContents()).join(' ');
  for (const label of zh ? ['已记录', '不确定', '失败'] : ['Recorded', 'Uncertain', 'Failed']) assert.ok(receiptText.includes(label));
  await page.locator('.exec-row').filter({ hasText: zh ? '已记录' : 'Recorded' }).click();
  assert.ok((await page.locator('.exec-detail').innerText()).includes(zh ? '不代表游戏内效果' : 'not an in-game effect'));
  await settleView(page);
  await page.screenshot({ path: path.join(report.output, 'political-execution-truth-tiers.png'), fullPage: true });
  report.checks.push('future GameDate schedule and recorded/uncertain/failed receipt labels verified in real UI');
}
module.exports = { verifyBackendHandoff, settleView };
