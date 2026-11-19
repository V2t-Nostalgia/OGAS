import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createAppI18n, applyLocale } from '../js/locales/index.js';
import { localizePresentation, messageText } from '../js/core/messages.js';
import { createApi, normalizeError, waitForJob } from '../js/core/api.js';
import { setupErrorText } from '../js/views/command.js';

test('setup diagnostics translate role and expert count without treating counts as roles', async () => {
  const i = await createAppI18n('zh-CN');
  assert.equal(setupErrorText(i.t, 'hima_experts_not_configured:need_3_got_0'), '专家组需要 3 个模型，当前已配置 0 个');
  assert.equal(setupErrorText(i.t, 'model_not_configured:supreme'), '最高领袖：尚未配置模型端点');
  assert.deepEqual(i.missing(), []);
});

test('translated transport errors still permit the existing reconnect polling behavior', async () => {
  for (const code of ['BACKEND_UNAVAILABLE', 'BACKEND_TIMEOUT']) {
    assert.equal(normalizeError({ code, message: '中文错误提示', status: null }).kind, 'transport');
  }
  let calls = 0;
  const api = { get: async () => ++calls === 1
    ? { ok: false, error: normalizeError({ code: 'BACKEND_UNAVAILABLE', message: '平台尚未就绪' }) }
    : { ok: true, data: { job_id: 'fixture', state: 'completed' } } };
  assert.equal((await waitForJob(api, { job_id: 'fixture', state: 'running' }, { sleep: async () => {}, maxPolls: 2 })).ok, true);
  assert.equal(calls, 2);
});

test('presentation descriptors localize nested roles while preserving raw game and model text', async () => {
  const i = await createAppI18n('zh-CN');
  const raw = {
    title: 'At war', detail: 'Active war against Fixture.', model_reply: 'At war', name: 'Fixture',
    _messages: { title: { key: 'platform.attention.war' }, detail: { key: 'platform.war_detail', params: { names: 'Fixture' } } },
  };
  const before = structuredClone(raw);
  const out = localizePresentation(raw, i.t);
  assert.equal(out.title, '交战中');
  assert.equal(out.detail, '正在与 Fixture 交战。');
  assert.equal(out.model_reply, 'At war');
  assert.equal(out.name, 'Fixture');
  assert.deepEqual(raw, before);
  assert.equal(messageText(i.t, { key: 'platform.setup_errors', params: { errors: [
    { key: 'setup.model_not_configured', params: { role: { key: 'role.supreme_leader' } } },
    { key: 'platform.expert_count', params: { required: 3, actual: 0 } },
    'Unrecognized diagnostic',
  ] } }), '最高领袖：尚未配置模型端点 / 专家组需要 3 个模型，当前已配置 0 个 / Unrecognized diagnostic');
  assert.deepEqual(i.missing(), []);
});

test('API translates presentation only, keeps raw inspection and error status across language switches', async () => {
  const i = await createAppI18n('zh-CN');
  const data = { reason: 'identity matches the current observation', _messages: { reason: { key: 'platform.identity.matches' } } };
  const api = createApi({ backend: { request: async ({ path }) => path.endsWith('/identity')
    ? { ok: true, data }
    : { ok: false, error: { status: 400, message: 'HTTP 400', payload: { error: 'Choose an existing Stellaris .sav file.', error_message: { key: 'platform.error.save_file' } } } },
  } }, { t: i.t });
  assert.equal((await api.get('identity')).data.reason, '身份与当前观测一致');
  assert.equal(api.lastResponses()[0].result.data.reason, data.reason);
  const rejected = await api.get('bad-save');
  assert.equal(rejected.error.status, 400);
  assert.equal(rejected.error.kind, 'validation');
  assert.equal(rejected.error.message, '请选择现有的群星 .sav 存档文件。');
  assert.ok(rejected.error.diagnostic.includes('Choose an existing'));
  await applyLocale(i, 'en');
  assert.equal((await api.get('identity')).data.reason, 'Identity matches the current observation');
});
