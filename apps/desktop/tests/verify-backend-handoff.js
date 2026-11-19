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
  assert.deepEqual(research.map(f => f.slot_status), ['selected', 'empty', 'unknown']);
  assert.equal(research[0].current.progress_points, 0);
  assert.equal(research[0].selection_started_at, null);
  assert.equal(research[0].stored_research_points, 42);
  await page.evaluate(() => { location.hash = '#/overview'; });
  await page.waitForSelector('#page-overview .research-row');
  const researchText = await page.locator('.research-row').allTextContents();
  assert.ok(researchText[0].includes(zh ? '进度：0 原始点数' : 'Progress: 0 raw points'));
  assert.ok(researchText[1].includes(zh ? '明确空闲' : 'Idle'));
  assert.ok(researchText[2].includes(zh ? '选择状态未知' : 'Selection unknown'));
  assert.ok(!researchText.join('').includes('%'));
  report.checks.push('real parsed fixture: selected zero, explicit idle, unknown queue, independent reserve, no inferred start/ETA/percentage');
  for (const role of ['coordinator', 'research']) {
    const rejected = await request('empires/0/config', { roles: { [role]: { model: { model: 'obsolete' } } } });
    assert.equal(rejected.ok, false);
    report.checks.push(`retired ${role} config explicitly rejected by real backend`);
  }
  await page.evaluate(() => { location.hash = '#/command/coordinator'; });
  await page.waitForFunction(() => document.querySelector('.chat-gate')?.textContent.includes('offline migration') || document.querySelector('.chat-gate')?.textContent.includes('离线迁移'));
  assert.equal(await page.locator('#page-command textarea').isDisabled(), true);
  await page.locator('.dept-btn').filter({ hasText: zh ? '经济与内政' : 'Economy' }).click();
  assert.equal(await page.locator('.chat-gate').innerText().then(s => /offline migration|离线迁移/.test(s)), false);
  report.checks.push('obsolete role route blocks composer; explicit Economy selection clears migration gate');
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
  const view = ok(await request('diplomacy/0'));
  assert.equal(view.country.control, 'human');
  assert.equal((await request('diplomacy/1')).ok, false, 'desktop must not impersonate peer');
  assert.equal((await request('diplomacy/0', { action: 'send_text', room_id: '!not-a-member', content: 'denied' })).ok, false);
  await page.evaluate(() => { location.hash = '#/diplomacy/politics'; });
  await page.getByRole('button', { name: zh ? '记录政治承诺' : 'Record commitment', exact: true }).click();
  await page.locator('.dip-right input[type=checkbox]').first().check();
  await page.locator('.dip-right textarea').fill('Smoke: discuss a future mineral supply agreement. Political intent only.');
  await page.getByLabel(zh ? '来源类别' : 'Source kind', { exact: true }).fill('operator_record');
  await page.getByLabel(zh ? '来源引用' : 'Source reference', { exact: true }).fill('bridge-smoke-20261114');
  await page.locator('.dip-right').getByRole('button', { name: zh ? '保存' : 'Save', exact: true }).click();
  await page.waitForFunction(() => window.__ogasBridge.store.get('diplomacy').data?.commitments.some(c => c.provenance.reference === 'bridge-smoke-20261114'));
  const recorded = ok(await request('diplomacy/0')).commitments.find(c => c.provenance.reference === 'bridge-smoke-20261114');
  assert.equal(recorded.state, 'active');
  assert.equal(recorded.country_id, '0');
  await page.getByRole('button', { name: zh ? '记录履约证据' : 'Record fulfillment evidence', exact: true }).click();
  await page.getByLabel(zh ? '来源类别' : 'Source kind', { exact: true }).fill('operator_record');
  await page.getByLabel(zh ? '来源引用' : 'Source reference', { exact: true }).fill('bridge-smoke-fulfillment');
  await page.locator('.dip-right').getByRole('button', { name: zh ? '保存' : 'Save', exact: true }).click();
  await page.waitForFunction(() => window.__ogasBridge.store.get('diplomacy').data?.commitments.some(c => c.state === 'fulfilled'));
  await page.getByRole('button', { name: zh ? '记录政治关系' : 'Record political relation', exact: true }).click();
  await page.locator('.dip-right input[type=radio]').first().check();
  await page.locator('.dip-right select').selectOption('friendly');
  await page.locator('.dip-right input[type=number]').fill('20');
  await page.getByLabel(zh ? '来源类别' : 'Source kind', { exact: true }).fill('operator_record');
  await page.getByLabel(zh ? '来源引用' : 'Source reference', { exact: true }).fill('bridge-smoke-relation');
  await page.locator('.dip-right').getByRole('button', { name: zh ? '保存' : 'Save', exact: true }).click();
  await page.waitForFunction(() => window.__ogasBridge.store.get('diplomacy').data?.relations.some(r => r.score === 20));
  const native = ok(await request('bridge/overview')).game_diplomacy;
  assert.equal(native.treaty_state.status, 'unknown');
  await settleView(page);
  await page.screenshot({ path: path.join(report.output, 'political-records.png'), fullPage: true });
  report.checks.push('real UI sourced commitment create/update and political relation; game treaties remain unknown');

  const draft = ok(await request('diplomacy/0', { action: 'joint_draft_create', publication_type: 'joint_statement', title: 'Smoke joint statement', body: 'Political statement only.', signatories: ['0', '1'] }));
  ok(await request('diplomacy/0', { action: 'joint_draft_approve', draft_id: draft.draft_id, revision: draft.revision, document_hash: draft.document_hash }));
  assert.equal((await request('diplomacy/0', { action: 'joint_draft_publish', draft_id: draft.draft_id })).ok, false);
  await page.evaluate(() => { location.hash = '#/diplomacy/documents'; });
  await page.getByRole('button').filter({ hasText: 'Smoke joint statement' }).first().click();
  await settleView(page);
  assert.equal(await page.locator('.dip-right .doc .seal').evaluate(el => el.scrollWidth <= el.clientWidth), true, 'full document identity wraps inside its detail panel');
  await page.screenshot({ path: path.join(report.output, 'independent-approval.png'), fullPage: true });
  report.checks.push('own exact revision approval retained; publication without peer approval refused; document UI inspected');
  const meetingSent = ok(await request('diplomacy/0', { action: 'meeting_request', recipients: ['1'], content: 'Smoke political discussion', urgency: 2 }));
  assert.ok(['sent', 'local'].includes(meetingSent.status));
  await page.evaluate(() => { location.hash = '#/diplomacy/meetings'; });
  await page.locator('.dip-meeting').filter({ hasText: 'Smoke political discussion' }).click();
  const refresh = page.locator('.dip-right').getByRole('button', { name: zh ? '刷新' : 'Refresh', exact: true });
  await refresh.click();
  await page.waitForFunction(() => window.__ogasBridge.store.get('diplomacy').data?.meetings.some(m => m.topic === 'Smoke political discussion'));
  const meeting = ok(await request('diplomacy/0')).meetings.find(m => m.topic === 'Smoke political discussion');
  assert.ok(meeting.participants.some(p => p.mxid === view.country.mxid));
  assert.equal(meeting.invitation_approvals.includes(view.identities.find(i => i.country_id === '1').mxid), false);
  await settleView(page);
  await page.screenshot({ path: path.join(report.output, 'meeting-independent-invitation.png'), fullPage: true });
  report.checks.push('real local meeting request and participant refresh UI; peer invitation never auto-approved');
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
