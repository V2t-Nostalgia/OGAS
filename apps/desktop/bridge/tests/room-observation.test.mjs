import assert from 'node:assert/strict';
import test from 'node:test';
import { createI18n } from '../js/core/i18n.js';
import en from '../js/locales/en.js';
import zh from '../js/locales/zh-CN.js';
import { classifyExecution, roomLockText } from '../js/logic/execution.js';
import { runtimeLabel } from '../js/logic/runtime-connection.js';
import { guardView } from '../js/logic/launch.js';

for (const locale of ['zh-CN', 'en']) test('Room reason and recovery in ' + locale, () => {
  const { t } = createI18n({ catalogs: { en, 'zh-CN': zh }, locale });
  const help = t('launch.room.help');
  assert.match(help, locale === 'en' ? /blank the first time/ : /第一次密码栏留空/);
  assert.match(help, locale === 'en' ? /room list/ : /房间列表/);
  for (const why of ["no_password","too_short","password_unreadable","connecting","password_required","wrong_password","sequence","target_mismatch","peer_mismatch","unsupported","no_challenge","different_server","expired","row_missing","digest_missing","digest_mismatch","connection_changed","lobby_mismatch","peer_missing","machine_missing","incomplete"]) {
    const sticky = ['no_password', 'too_short'].includes(why);
    const room = { room_state: sticky ? 'uncontrolled' : 'unknown', room_reason: why,
      write_allowed: false, sticky_locked: sticky };
    const session = { multiplayer_guard: room, autonomy_revocation_reason: sticky ? 'multiplayer_uncontrolled' : null };
    const view = guardView(null, { session });
    assert.equal(view.state, 'locked');
    const text = roomLockText(t, view.room, view.revoked);
    assert.equal(runtimeLabel(t, session), text);
    assert.ok(text.includes(help) && text.includes(t('launch.room.' + why)));
    assert.ok(!text.includes('launch.room.'));
    assert.equal(text.includes(t('launch.room.sticky')), sticky);
  }
  const verified = { room_state: 'controlled', room_reason: 'verified', write_allowed: false };
  assert.equal(runtimeLabel(t, { multiplayer_guard: verified }), t('launch.room.waiting'));
  const live = { ...verified, write_allowed: true, sticky_locked: false };
  assert.equal(guardView({ multiplayer_guard: live }, null).state, 'allowed');
  for (const session of [{ sticky_locked: true }, { multiplayer_guard: verified }]) {
    assert.equal(guardView({ multiplayer_guard: live }, { session }).state, 'locked');
  }
  const receipt = classifyExecution({ phase: 'verified', raw_state: 'confirmed_by_live_read',
    verification_tier: 'live_read', plan_id: 'p' });
  assert.equal(receipt.effect, true);
  assert.equal(receipt.terminal, true);
  assert.equal(t(receipt.labelKey), locale === 'en' ? 'Confirmed by live read' : '已由实时读数确认');
  assert.notEqual(receipt.labelKey, classifyExecution({ raw_state: 'confirmed_by_save' }).labelKey);
  assert.equal(classifyExecution({ raw_state: 'provisional_pending_save' }).effect, false);
  assert.equal(guardView({ multiplayer_guard: { ...live, sticky_locked: true } }, null).state, 'locked');
});
