import assert from 'node:assert/strict';
import test from 'node:test';
import { createI18n } from '../js/core/i18n.js';
import en from '../js/locales/en.js';
import zh from '../js/locales/zh-CN.js';
import { revocationText, revokedFailureText } from '../js/logic/execution.js';
import { chatDelivery } from '../js/logic/conversation.js';
import { guardView } from '../js/logic/launch.js';

for (const [locale, expected] of [
  ['zh-CN', '多人保护已锁定（尝试主持多人游戏）。本次运行期间不会恢复。请关闭并重新启动 OGAS。'],
  ['en', 'Multiplayer protection is locked (attempted to host a multiplayer game). It will stay locked for this run. Close and restart OGAS.'],
]) test(`revocation overrides a new game's single-player display in ${locale}`, () => {
  const { t } = createI18n({ catalogs: { en, 'zh-CN': zh }, locale });
  const reason = 'multiplayer_host_attempt';
  const live = { multiplayer_guard: { installed: true, sticky_locked: false, write_allowed: true } };
  const revoked = { ...live, autonomy_revocation_reason: reason };
  assert.equal(guardView(live, { session: live }).state, 'allowed');
  for (const view of [guardView(revoked, { session: live }), guardView(live, { session: revoked })]) {
    assert.equal(view.state, 'locked');
    assert.equal(view.lamp, 'alert');
    assert.equal(revocationText(t, view.reason), expected);
  }
  assert.equal(live.multiplayer_guard.write_allowed, true);
  assert.equal(chatDelivery(t, { error: 'multiplayer_autonomy_revoked: multiplayer_host_attempt' }), expected);
  assert.equal(chatDelivery(t, null, { payload: { error: 'multiplayer_locked' } }, reason), expected);
  assert.equal(revokedFailureText(t, 'multiplayer_locked', reason), expected);
  assert.equal(revokedFailureText(t, 'game_not_paused', reason), null);
  assert.match(revocationText(t, 'multiplayer_join_attempt'), locale === 'en' ? /join/ : /加入/);
  assert.doesNotMatch(revocationText(t, 'multiplayer_guard_invalid_flag'), /multiplayer_guard/);
});
