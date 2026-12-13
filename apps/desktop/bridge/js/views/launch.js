// Settings › Launch Stellaris and Settings › Mod playsets (T-033 backend contract).
// Session mode and reason, launch preflight, launch / plain / read-only actions and
// the outcome; playset list, editor, Launcher import and dlc_load.json restore.

import { createSinglePlayer } from './single-player.js';
import { h, mount } from '../core/dom.js';
import { fmtAgo, fmtDateTime } from '../core/format.js';
import { waitForJob } from '../core/api.js';
import { rulesIndexPresentation } from '../logic/rules-index.js';
import { definitionSelfcheck, definitionUnavailableText } from '../logic/native-definitions.js';
import { revocationText, roomLockText } from '../logic/execution.js';
import {
  planningMode, reasonCode, outcomeView, preflightRows, launchAvailability, guardView, modeSourceKey,
  currentPlayset, entryBadges, sourceKey, moveOperation, toggleOperation, addOperation, removeOperation,
  modsPayload, addableMods, errorCode, validName, RESTRICTED_FEATURES, AVAILABLE_FEATURES, ERROR_CODES,
  campaignBinding, campaignMismatch, editionSelectionView, editionStatusLabel, editionActionLabels, editionUnpricedNotice,
  observeLaunch, shouldRecheckLaunch, guardMatchesLaunch,
} from '../logic/launch.js';
import { stateBox, detailToggle, errorState, actionButton, check, defList, gateNote, lamp, modal } from './ui.js';

const LONG = 180000;
const PATH_KEYS = ['game_executable', 'native_runtime_dir', 'steam_root', 'mod_user_data_dir'];
const ADD_LIST_LIMIT = 40;

export function createLaunchSettings(ctx, { block, rerender, visible }) {
  const { t, store, api } = ctx;
  let preflight = null;          // GET launch/preflight data | {error}
  let preflightLoading = false;
  let lifecycle = null;
  let preflightAt = 0;
  let launching = null;          // {state} while the launch job runs
  let launchPane = null;
  let resume = false;
  let selectedId = null;         // playset shown in the editor
  let catalog = null;            // GET mods data | {error}
  let addQuery = '';
  let renameDraft = null;
  let copyDraft = null;
  let createDraft = '';
  let dlcLoad = null;            // GET playsets/dlc_load data | {error}

  const statusData = () => (store.get('status') || {}).data || null;
  const launchData = () => (store.get('launch') || {}).data || null;
  const lastLaunch = () => launchData()?.session_launch || launchData()?.last_launch;
  const lastBinding = () => {
    const outcome = launchData()?.session_launch;
    const status = statusData();
    return guardMatchesLaunch(outcome, status?.session?.multiplayer_guard) ? campaignBinding(status) : null;
  };
  const playsetsSlice = () => store.get('playsets') || {};
  const reasonText = (code, fallback) => (reasonCode(code) ? t(`launch.reason.${code}`) : fallback || code || '—');
  const nextText = (code) => (reasonCode(code) ? t(`launch.next.${code}`) : null);

  // Localize a backend refusal that carries a known code; keep the original text visible.
  function localized(res) {
    if (res.ok) return res;
    const code = errorCode(res.error);
    const text = ERROR_CODES.includes(code) ? t(`launch.err.${code}`) : '';
    return text ? { ...res, error: { ...res.error, message: `${text} (${res.error.message})` } } : res;
  }
  const refreshAll = () => { for (const k of ['status', 'launch', 'playsets']) ctx.data.refresh(k); };

  async function loadPreflight() {
    if (preflightLoading) return;
    const requestedLaunch = observeLaunch(lifecycle, lastLaunch(), lastBinding());
    preflightLoading = true;
    const r = await api.get('launch/preflight', { timeoutMs: LONG });
    preflightLoading = false;
    preflightAt = Date.now();
    const active = observeLaunch(lifecycle, lastLaunch(), lastBinding());
    if (requestedLaunch?.id !== active?.id) {
      if (visible('launch')) loadPreflight();
      return;
    }
    const next = r.ok ? r.data : { error: r.error };
    const changed = JSON.stringify(next) !== JSON.stringify(preflight);
    preflight = next;
    lifecycle = observeLaunch(active, lastLaunch(), lastBinding(), r.ok ? next : null, new Date(preflightAt).toISOString());
    if (visible('launch') && (changed || lifecycle?.exitObservedAt !== active?.exitObservedAt)) rerender();
  }
  function followLaunch() {
    const slice = store.get('launch');
    if (slice.loading || slice.error || !visible('launch')) return;
    const outcome = lastLaunch();
    lifecycle = observeLaunch(lifecycle, outcome, lastBinding());
    if (!launching && Date.now() - preflightAt >= 4500 && shouldRecheckLaunch(outcome, slice.data?.multiplayer_guard, lifecycle)) loadPreflight();
  }
  async function loadCatalog() {
    const r = await api.get('mods', { timeoutMs: LONG });
    catalog = r.ok ? r.data : { error: r.error };
    if (visible('playsets')) rerender();
  }
  async function loadDlcLoad() {
    const r = await api.get('playsets/dlc_load');
    dlcLoad = r.ok ? r.data : { error: r.error };
    if (visible('playsets')) rerender();
  }

  // ------------------------------------------------------------ session mode
  function modeBlock() {
    const mode = planningMode(statusData());
    if (!mode) return block(t('launch.mode'), null, stateBox('loading', t('state.loading')));
    const readOnly = mode.mode === 'read_only_planning';
    const code = mode.reason_code;
    const adapterMissing = !readOnly && preflight?.edition_selection?.status === 'no_match';
    return block(t('launch.mode'), t('launch.mode_desc'),
      h('div', { class: `launch-mode ${readOnly ? 'read-only' : adapterMissing ? 'adapter-missing' : 'native'}`, role: 'status' },
        lamp(readOnly || adapterMissing ? 'caution' : 'ok'),
        h('div', { class: 'col', style: { gap: '.2rem' } },
          h('span', { class: 'ttl' }, t(readOnly ? 'launch.mode.read_only'
            : adapterMissing ? 'launch.mode.adapter_missing' : 'launch.mode.native')),
          readOnly || adapterMissing ? h('span', null, reasonText(adapterMissing ? 'unsupported_game_version' : code))
            : h('span', { class: 'dim small' }, t('launch.mode.native_desc')),
          readOnly && nextText(code) ? h('span', { class: 'small' }, nextText(code)) : null,
          readOnly && mode.detail ? h('span', { class: 'verbatim tiny' }, String(mode.detail)) : null,
          !adapterMissing ? h('span', { class: 'tiny dim' }, [
            t(modeSourceKey(mode, launchData())),
            mode.since ? ` · ${fmtAgo(mode.since, Date.now(), t)}` : '',
          ].join('')) : null)),
      readOnly ? h('div', { class: 'split' },
        h('div', { class: 'stack' }, h('div', { class: 'label' }, t('launch.restricted')),
          h('ul', { class: 'feature-list off' }, (mode.restricted_features || RESTRICTED_FEATURES).map((f) => h('li', null, lamp('off'), t(`launch.feature.${f}`, { default: f }))))),
        h('div', { class: 'stack' }, h('div', { class: 'label' }, t('launch.available')),
          h('ul', { class: 'feature-list on' }, (mode.available_features || AVAILABLE_FEATURES).map((f) => h('li', null, lamp('ok'), t(`launch.feature.${f}`, { default: f })))))) : null,
      readOnly && mode.upgrade_path && code !== 'unsupported_game_version'
        ? h('div', { class: 'notice-line' }, t(`launch.upgrade.${mode.upgrade_path}`, { default: mode.upgrade_path })) : null);
  }

  // ------------------------------------------------------------ campaign in the game (T-058 / T-070)
  // Shown when the game is confirmed to be in another campaign than the bound one
  // (from the live native runtime, or from save fallback when the runtime cannot answer).
  function campaignBlock() {
    const b = campaignBinding(statusData());
    if (!b?.bound?.campaign) return null;
    if (b.state !== 'campaign_mismatch') {
      const confirmed = b.state === 'bound';
      const source = b.source === 'runtime' ? 'launch.campaign.source_runtime' : 'launch.campaign.source_save';
      return block(t('launch.campaign.title'), null,
        h('div', { class: 'notice-line', role: 'status' },
          lamp(confirmed ? 'ok' : 'caution'),
          h('span', null, confirmed
            ? t('launch.campaign.bound', { campaign: b.actual?.campaign_name || b.bound.campaign,
              directory: b.bound.campaign, evidence: t(source) })
            : t('launch.campaign.pending', { directory: b.bound.campaign }))));
    }
    const a = b.actual;
    if (!a) return null;
    const campaign = a.campaign_name ? a.campaign_name + ' (' + a.campaign + ')' : a.campaign;
    const isUuid = b.reason === 'galaxy_uuid_mismatch';
    const isRuntime = b.source === 'runtime' || !a.save_name;
    const heading = isUuid ? t('launch.campaign.uuid_mismatch') : t('launch.campaign.mismatch');
    const facts = isUuid
      ? t('launch.campaign.facts_uuid', {
        empire: a.empire_name || '—', date: a.game_date || '—', campaign: a.campaign,
        actual_uuid: a.galaxy_uuid || '—', bound: b.bound.campaign, bound_uuid: b.bound.galaxy_uuid || '—',
      })
      : isRuntime
        ? t('launch.campaign.facts_runtime', {
          empire: a.empire_name || '—', date: a.game_date || '—', campaign, bound: b.bound.campaign,
        })
        : t('launch.campaign.facts', {
          empire: a.empire_name || '—', date: a.game_date || '—', save: a.save_name, campaign,
          at: a.written_at ? fmtAgo(a.written_at, Date.now(), t) : '—', bound: b.bound.campaign,
        });
    const wayBack = isRuntime
      ? t('launch.campaign.way_back_runtime', { bound: b.bound.campaign })
      : t('launch.campaign.way_back', { bound: b.bound.campaign });
    return block(t('launch.campaign.title'), null,
      h('div', { class: 'launch-mode read-only', role: 'status' },
        lamp('alert'),
        h('div', { class: 'col', style: { gap: '.2rem' } },
          h('span', { class: 'ttl' }, heading),
          h('span', null, facts),
          h('span', { class: 'small' }, t('launch.campaign.writes_off')))),
      h('ul', { class: 'feature-list' },
        h('li', null, lamp('info'), wayBack),
        h('li', null, lamp('info'), t('launch.campaign.way_switch', { campaign: a.campaign }))),
      h('div', { class: 'row wrap-row' }, h('button', { type: 'button', class: 'btn', on: { click: () => ctx.returnToLogin() } }, t('set.switch_identity'))),
      h('div', { class: 'tiny dim' }, t('launch.campaign.lag')));
  }

  // ------------------------------------------------------------ launch
  function renderLaunch(root) {
    if (!preflight && !preflightLoading) loadPreflight();
    const list = playsetsSlice().data;
    const playset = currentPlayset(list);
    const sessionLaunch = (launchData() || {}).session_launch || null;
    const avail = launchAvailability({ status: statusData(), preflight: preflight && !preflight.error ? preflight : null, playset, launching: !!launching, sessionLaunch });
    const rows = preflight && !preflight.error ? preflightRows(preflight, sessionLaunch) : [];
    const checkList = preflight && preflight.error ? errorState(t, preflight.error, t('launch.preflight_unavailable'))
      : !preflight ? stateBox('loading', t('launch.checking'))
        : h('ol', { class: 'preflight' }, rows.map((r) => h('li', { 'data-state': r.state },
          lamp(r.state === 'ok' ? 'ok' : r.state === 'failed' ? 'alert' : r.state === 'ours' ? 'info' : 'off'),
          h('div', { class: 'col', style: { gap: '.1rem' } },
            h('span', null, r.state === 'ours'
              ? t('launch.check.game_not_running.ours', { pid: r.pid ?? '—' })
              : r.state === 'failed'
                ? t(`launch.check.${r.id}.failed`)
                : t(`launch.check.${r.id}`)),
            r.state === 'ours' ? h('span', { class: 'small dim' }, t('launch.check.game_not_running.ours_note')) : null,
            r.state === 'failed' ? h('span', { class: 'small fix' }, t(`launch.check.${r.id}.fix`)) : null,
            r.state === 'skipped' ? h('span', { class: 'tiny dim' }, t('launch.check.skipped')) : null))));
    const edition = editionSelectionView(preflight);
    const unpricedNotice = editionUnpricedNotice(t, edition?.selected, ctx.i18n.locale);
    const selection = edition && h('div', { class: 'col small' },
      edition.selected
        ? h('span', null, t('launch.edition.selected', {
          version: edition.selected.game_version,
          profile: edition.selected.profile_id,
          status: editionStatusLabel(t, edition.selected),
        }))
        : h('span', { class: 'fix' }, edition.status === 'ambiguous'
          ? t('launch.edition.ambiguous') : t('launch.edition.no_match')),
      edition.selected?.status === 'adaptation_baseline'
        ? h('span', { class: 'tiny dim' }, t('launch.edition.baseline_help')) : null,
      edition.selected?.actions?.length
        ? h('span', { class: 'tiny dim' }, editionActionLabels(t, edition.selected, ctx.i18n.locale)) : null,
      unpricedNotice ? h('span', { class: 'tiny fix' }, unpricedNotice) : null,
      edition.seatVerification.map(row => h('span', { class: 'tiny dim' },
        t(row.seat_guard_verification === 'live' ? 'launch.edition.seat_live' : 'launch.edition.seat_offline',
          { version: row.game_version }))),
      h('span', { class: 'tiny dim' }, t('launch.edition.identity', { size: edition.size, sha: edition.sha256 })),
      !edition.selected ? h('span', { class: 'dim' }, t('launch.edition.installed', {
        versions: edition.installed || t('launch.edition.none'),
      })) : null,
      edition.invalid ? h('span', { class: 'dim' }, t('launch.edition.invalid', { profiles: edition.invalid })) : null);
    const launchBtn = (kind) => actionButton(ctx, {
      label: t(`launch.action.${kind}`),
      confirmLabel: kind === 'plain' ? t('launch.action.plain_confirm') : null,
      cls: kind === 'launch' ? 'btn primary' : kind === 'plain' ? 'btn' : 'btn ghost',
      detail: false,
      run: () => runLaunch(kind, playset?.playset_id),
      classify: (outcome) => {
        const v = outcomeView(outcome);
        return { tier: v ? v.tier : 'uncertain', labelKey: v ? `launch.status.${v.status}` : 'tier.uncertain' };
      },
    });
    // A checkbox blur and a poll can both refresh settings between pointerdown and
    // pointerup. Keep the actual button attached unless its operation changes.
    const scope = JSON.stringify([ctx.i18n.locale, playset?.playset_id]);
    const key = JSON.stringify([avail.primary, avail.secondary]);
    if (launchPane?.scope !== scope || launchPane.section.parentNode !== root) {
      const top = h('div', { style: { display: 'contents' } });
      const rest = h('div', { style: { display: 'contents' } });
      const section = h('div', { class: 'set-section' }, top, createSinglePlayer(ctx), rest);
      mount(root, section);
      launchPane = { scope, section, top, rest };
    }
    if (launchPane.key !== key) {
      const details = h('div', { style: { display: 'contents' } });
      const actions = [avail.primary, ...avail.secondary].filter(Boolean).map(launchBtn);
      const controls = block(t('launch.title'), t('launch.desc'),
        check(t('launch.resume'), resume, (v) => { resume = v; }, { help: t('launch.resume_help') }),
        h('div', { class: 'row wrap-row' }, ...actions), details);
      mount(launchPane.top, controls);
      Object.assign(launchPane, { key, details });
    }
    const why = avail.reason && !avail.primary ? t(`launch.why.${avail.reason}`, { default: reasonText(avail.reason) }) : null;
    mount(launchPane.details,
      launching ? h('div', { class: 'notice-line info launch-progress', role: 'status' }, lamp('working'), t(`launch.progress.${launching.state === 'queued' ? 'queued' : 'running'}`)) : null,
      why ? gateNote(why) : null,
      avail.primary === 'read_only' ? h('p', { class: 'tiny dim' }, t('launch.read_only_note')) : null,
      avail.primary === 'plain' ? h('p', { class: 'tiny dim' }, t('launch.plain_note')) : null,
      h('div', { class: 'row wrap-row launch-playset' },
        h('span', { class: 'label' }, t('launch.playset')),
        playset ? h('span', { class: 'nm' }, playset.name) : h('span', { class: 'dim' }, t('launch.no_playset')),
        playset ? h('span', { class: `badge-s ${playset.summary.launchable ? 'on' : 'alert'}` },
          playset.summary.launchable ? ctx.plural('launch.enabled_n', playset.summary.enabled_count) : ctx.plural('launch.blocking_n', playset.summary.blocking_count)) : null,
        h('a', { class: 'btn small ghost', href: '#/settings/playsets' }, t('launch.manage_playsets'))),
      h('div', { class: 'row wrap-row' }, h('span', { class: 'label' }, t('launch.preflight')), h('span', { class: 'spacer' }),
        h('button', { type: 'button', class: 'btn small ghost', disabled: preflightLoading, on: { click: () => loadPreflight() } }, t('launch.recheck'))),
      checkList,
      selection,
      h('p', { class: 'tiny dim' }, t('launch.never_attach')));
    mount(launchPane.rest, campaignBlock(), modeBlock(), outcomeBlock(), rulesBlock(), definitionBlock(), pathsBlock());
  }

  async function runLaunch(kind, displayedPlaysetId) {
    const playset = currentPlayset(playsetsSlice().data);
    const avail = launchAvailability({ status: statusData(), preflight: preflight?.error ? null : preflight,
      playset, launching: !!launching, sessionLaunch: launchData()?.session_launch });
    if (![avail.primary, ...avail.secondary].includes(kind)) {
      return { ok: false, error: { message: t(`launch.why.${avail.reason}`, { default: reasonText(avail.reason) }) } };
    }
    if (playset?.playset_id !== displayedPlaysetId) {
      rerender();
      return { ok: false, error: { message: t('launch.playset_changed') } };
    }
    const body = { continue_last_save: resume };
    if (kind === 'plain') body.plain = true;
    if (playset) body.playset_id = playset.playset_id;
    launching = { state: 'queued' };
    rerender();
    const r = await api.post('launch', body, { timeoutMs: 60000 });
    if (!r.ok) { launching = null; rerender(); return localized(r); }
    const done = await waitForJob(api, r.data.job, { intervalMs: 800, onUpdate: (j) => {
      if (launching.state !== j.state) { launching = { state: j.state }; if (visible('launch')) rerender(); }
    } });
    launching = null;
    refreshAll();
    loadPreflight();
    setTimeout(rerender, 400);
    if (!done.ok) return { ok: false, error: done.error || { message: t('login.job.failed') } };
    return { ok: true, data: done.job.result };
  }

  function outcomeBlock() {
    const data = launchData();
    const outcome = lastLaunch();
    if (!outcome) return block(t('launch.last'), null, stateBox('empty', null, t('launch.no_launch')));
    const v = outcomeView(outcome);
    const exited = observeLaunch(lifecycle, outcome, lastBinding())?.exitObservedAt;
    const incomplete = exited && !lifecycle.bound && lifecycle.awaitingBinding;
    const c = v.consistency;
    const guard = guardView(data, statusData());
    const runtimeReady = !exited && outcome.status === 'launched' && outcome.runtime_ready === true;
    return block(t('launch.last'), null,
      h('div', { class: `launch-outcome s-${exited ? 'exited' : v.status}`, role: 'status' },
        lamp(exited ? 'off' : v.lamp),
        h('div', { class: 'col', style: { gap: '.2rem' } },
          h('span', { class: 'ttl' }, t(exited ? 'launch.status.exited' : `launch.status.${v.status}`)),
          incomplete ? h('span', { class: 'small' }, t('launch.exit.incomplete')) : null,
          !exited && v.rawReason ? h('span', null, reasonText(v.rawReason, outcome.reason)) : null,
          !exited && v.rawReason && nextText(v.rawReason) ? h('span', { class: 'small' }, nextText(v.rawReason)) : null,
          !exited && v.detail ? h('span', { class: 'verbatim tiny' }, v.detail) : null)),
      defList([
        [t('launch.playset'), v.playsetName],
        [t('launch.pid'), v.pid ? String(v.pid) : null],
        [t('launch.finished'), v.finishedAt ? fmtAgo(v.finishedAt, Date.now(), t) : null],
        [t('launch.exit.detected_at'), exited ? fmtDateTime(exited) : null],
        runtimeReady ? [t('launch.runtime'), h('span', { class: 'row' }, lamp('ok'), t('launch.runtime_ready'))] : null,
        guard && (!exited || guard.revoked) ? [t('launch.guard'), h('span', { class: 'row', style: { gap: '.45rem' } }, lamp(guard.lamp),
          h('span', null, roomLockText(t, guard.room, guard.revoked) || (guard.revoked ? revocationText(t, guard.reason) : t(guard.key))))] : null,
      ]),
      v.problems.length ? h('div', { class: 'stack' }, h('div', { class: 'label' }, t('launch.problems')),
        h('ul', { class: 'tiny' }, v.problems.map((p) => h('li', null, `${p.name || p.mod_id} — ${t(`launch.mod.status.${p.status}`, { default: p.status })}`)))) : null,
      v.mismatches.length ? h('div', { class: 'notice-line alert' }, ctx.plural('launch.mismatches', v.mismatches.length)) : null,
      v.strayPids.length ? h('div', { class: 'notice-line alert' }, t('launch.stray', { pids: v.strayPids.join(', ') })) : null,
      c ? consistencyLine(c) : null);
  }

  function consistencyLine(c) {
    const status = ['unverified', 'consistent', 'inconsistent'].includes(c.status) ? c.status : 'unverified';
    return h('div', { class: `notice-line ${status === 'inconsistent' ? 'alert' : status === 'consistent' ? 'info' : ''}` },
      h('div', { class: 'col', style: { gap: '.15rem' } },
        h('span', null, t(`launch.consistency.${status}`)),
        status === 'inconsistent' ? h('span', { class: 'tiny' }, t('launch.consistency.lists', {
          missing: (c.not_loaded || []).join(', ') || '—', unexpected: (c.unexpected || []).join(', ') || '—' })) : null,
        c.set_evidence && c.set_evidence.save_name ? h('span', { class: 'tiny dim' }, t('launch.consistency.from', {
          save: c.set_evidence.save_name, campaign: c.set_evidence.campaign || '—' })) : null,
        h('span', { class: 'tiny dim' }, t('launch.consistency.evidence'))));
  }

  // Paths the launch uses (GET launch → paths): shown, and overridable with the desktop dialogs.
  function pathsBlock() {
    const paths = (launchData() || {}).paths;
    if (!paths) return null;
    const desktop = ctx.desktop;
    const pick = async (key) => {
      const dialogs = desktop && desktop.dialogs;
      const raw = key === 'game_executable' ? await dialogs.chooseGame() : await dialogs.chooseDirectory(t(`launch.path.${key}`));
      const value = raw && typeof raw === 'object' ? (raw.ok ? raw.data : '') : raw;
      if (!value) return { ok: false, error: { message: t('login.dialog_cancelled') } };
      return save({ [key]: value });
    };
    const save = async (patch) => {
      const r = await api.post('settings', patch);
      if (r.ok) { preflight = null; ctx.data.refresh('launch'); loadPreflight(); }
      return r;
    };
    const canPick = (key) => !!(desktop && desktop.dialogs && (key === 'game_executable' ? desktop.dialogs.chooseGame : desktop.dialogs.chooseDirectory));
    return block(t('launch.paths'), t('launch.paths_desc'),
      h('dl', { class: 'deflist launch-paths' }, PATH_KEYS.flatMap((key) => {
        const p = paths[key] || {};
        return [h('dt', null, t(`launch.path.${key}`)), h('dd', null,
          h('div', { class: 'row wrap-row' },
            lamp(p.exists ? 'ok' : 'alert'),
            h('span', { class: 'mono small grow' }, p.value || t('launch.path.missing')),
            h('span', { class: 'badge-s' }, t(`launch.path.source.${['setting', 'detected', 'missing'].includes(p.source) ? p.source : 'missing'}`)),
            actionButton(ctx, { label: t('launch.path.change'), cls: 'btn small ghost', detail: false,
              disabled: canPick(key) ? null : t('launch.path.no_dialog'), run: () => pick(key) }),
            p.source === 'setting' ? actionButton(ctx, { label: t('launch.path.auto'), cls: 'btn small ghost', detail: false,
              run: () => save({ [key]: '' }) }) : null))];
      })));
  }

  function rulesBlock() {
    const index = statusData()?.rules_index;
    const view = rulesIndexPresentation(t, index);
    if (!view) return null;
    return block(t('rules.index.section'), null,
      h('div', { class: 'notice-line', role: 'status' }, lamp(index.stage === 'failed' ? 'alert' : 'info'),
        h('div', { class: 'col' }, h('strong', null, view.title), h('span', null, view.detail),
          view.recovery ? h('span', null, view.recovery) : null,
          index.error ? h('details', { class: 'more' }, h('summary', null, t('common.details')),
            h('div', { class: 'verbatim tiny' }, index.error)) : null)));
  }

  function definitionBlock() {
    const check = definitionSelfcheck(statusData());
    if (!check) return null;
    const unavailable = (check.tables || []).filter(table => table.qualified === false);
    return block(t('native.definitions.section'), null,
      h('div', { class: 'notice-line', role: 'status' }, lamp('info'),
        h('div', { class: 'col' },
          h('strong', null, t(`native.definitions.${check.state}`)),
          unavailable.map(row => h('div', null, definitionUnavailableText(t, row.table), detailToggle(t, row))))));
  }

  // ------------------------------------------------------------ playsets
  function selected(list) {
    const all = (list && list.playsets) || [];
    if (!all.length) return null;
    return all.find((p) => p.playset_id === selectedId) || currentPlayset(list) || all[0];
  }

  async function mutate(path, body) {
    const r = localized(await api.post(path, body, { timeoutMs: 60000 }));
    if (r.ok) { ctx.data.refresh('playsets'); ctx.data.refresh('launch'); setTimeout(rerender, 500); }
    return r;
  }

  function listBlock(list) {
    const all = (list && list.playsets) || [];
    const sel = selected(list);
    const create = actionButton(ctx, {
      label: t('playset.create'), cls: 'btn small primary', detail: false,
      disabled: () => validName(createDraft) ? null : t('playset.name_rule'),
      run: async () => {
        const r = await mutate('playsets', { name: validName(createDraft), mods: [],
          make_current: !playsetsSlice().data?.playsets?.length });
        if (r.ok) { selectedId = r.data.playset_id; createDraft = ''; }
        return r;
      },
      classify: () => ({ tier: 'recorded', labelKey: 'playset.created' }),
    });
    const name = h('input', { type: 'text', maxlength: 100, value: createDraft,
      placeholder: t('playset.new_ph'), 'aria-label': t('playset.new_name'),
      on: { input: (e) => { createDraft = e.target.value; create.refresh(); } } });
    return block(t('playset.list'), t('playset.list_desc'),
      all.length ? h('div', { class: 'playset-list', role: 'listbox', 'aria-label': t('playset.list') }, all.map((p) =>
        h('button', { type: 'button', role: 'option', class: 'op-card', 'aria-selected': String(sel && p.playset_id === sel.playset_id),
          on: { click: () => { selectedId = p.playset_id; renameDraft = null; copyDraft = null; rerender(); } } },
          h('div', { class: 'row' }, lamp(p.summary.launchable ? 'ok' : 'alert'), h('span', { class: 'nm grow' }, p.name),
            p.is_current ? h('span', { class: 'badge-s on' }, t('playset.current')) : null,
            p.origin && p.origin.kind !== 'ogas' ? h('span', { class: 'badge-s' }, t(`playset.origin.${p.origin.kind}`, { default: p.origin.kind })) : null),
          h('div', { class: 'tiny dim' }, t('playset.counts', { mods: p.summary.mod_count, enabled: p.summary.enabled_count }),
            p.summary.blocking_count ? h('span', { class: 'refused' }, ` · ${ctx.plural('launch.blocking_n', p.summary.blocking_count)}`) : null,
            p.summary.version_mismatch_count ? h('span', { class: 'warn-text' }, ` · ${ctx.plural('playset.version_n', p.summary.version_mismatch_count)}`) : null))))
        : stateBox('empty', t('playset.none_head'), t('playset.none')),
      h('div', { class: 'row wrap-row' }, name, create,
        h('button', { type: 'button', class: 'btn small', on: { click: () => openImport() } }, t('playset.import'))));
  }

  function editorBlock(list) {
    const p = selected(list);
    if (!p) return null;
    const entries = p.entries || [];
    const latest = () => playsetsSlice().data?.playsets?.find(item => item.playset_id === p.playset_id);
    const edit = (id, operation) => async event => {
      const current = latest();
      const rows = current?.entries || [];
      const entry = rows.find(item => item.mod_id === id);
      if (!entry) return;
      const op = operation(entry, rows, event);
      if (!op) return;
      const r = await mutate(`playsets/${current.playset_id}/mods`, modsPayload(current, op));
      if (!r.ok) ctx.flash(r.error.message);
    };
    const rowFor = (e, i) => h('li', { class: `mod-row${e.enabled ? '' : ' off'}`, 'data-status': e.status },
      h('span', { class: 'pos mono' }, String(i + 1).padStart(2, '0')),
      h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: e.enabled, 'aria-label': t('playset.enabled'), on: { change: edit(e.mod_id, (entry, _rows, event) => entry.enabled === event.target.checked ? null : toggleOperation(entry)) } })),
      h('div', { class: 'col', style: { gap: '.1rem', minWidth: 0 } },
        h('span', { class: 'nm' }, e.name || e.mod_id),
        h('div', { class: 'row wrap-row tiny' },
          h('span', { class: `badge-s src-${e.source === 'steam' ? 'steam' : 'local'}` }, t(sourceKey(e.source))),
          ...entryBadges(e).map((b) => h('span', { class: `badge-s ${b.cls}` }, t(b.key))),
          e.steam_id ? h('span', { class: 'dim mono' }, e.steam_id) : null)),
      h('div', { class: 'row mod-acts' },
        h('button', { type: 'button', class: 'icon-btn', title: t('playset.up'), 'aria-label': t('playset.up'), disabled: i === 0, on: { click: edit(e.mod_id, (entry, rows) => moveOperation(rows, entry.mod_id, -1)) } }, '↑'),
        h('button', { type: 'button', class: 'icon-btn', title: t('playset.down'), 'aria-label': t('playset.down'), disabled: i === entries.length - 1, on: { click: edit(e.mod_id, (entry, rows) => moveOperation(rows, entry.mod_id, 1)) } }, '↓'),
        h('button', { type: 'button', class: 'icon-btn', title: t('playset.remove'), 'aria-label': t('playset.remove'), on: { click: edit(e.mod_id, entry => removeOperation(entry.mod_id)) } }, '×')));
    const renameInput = h('input', { type: 'text', maxlength: 100, value: renameDraft ?? p.name, 'aria-label': t('playset.rename'), on: { input: (e) => { renameDraft = e.target.value; rename.refresh(); } } });
    const copyInput = h('input', { type: 'text', maxlength: 100, value: copyDraft ?? t('playset.copy_name', { name: p.name }), 'aria-label': t('playset.copy'), on: { input: (e) => { copyDraft = e.target.value; copy.refresh(); } } });
    const gone = () => ({ ok: false, error: { message: t('playset.unavailable') } });
    const rename = actionButton(ctx, {
      label: t('playset.rename'), cls: 'btn small', detail: false,
      disabled: () => validName(renameDraft ?? latest()?.name) ? null : t('playset.name_rule'),
      run: async () => {
        const current = latest();
        if (!current) return gone();
        const r = await mutate(`playsets/${current.playset_id}/rename`, {
          name: validName(renameDraft ?? current.name), expected_revision: current.revision });
        if (r.ok) renameDraft = null;
        return r;
      },
    });
    const copy = actionButton(ctx, {
      label: t('playset.copy'), cls: 'btn small', detail: false,
      disabled: () => validName(copyDraft ?? t('playset.copy_name', { name: latest()?.name })) ? null : t('playset.name_rule'),
      run: async () => {
        const current = latest();
        if (!current) return gone();
        const r = await mutate(`playsets/${current.playset_id}/copy`, {
          name: validName(copyDraft ?? t('playset.copy_name', { name: current.name })) });
        if (r.ok) { selectedId = r.data.playset_id; copyDraft = null; }
        return r;
      },
    });
    return block(p.name, null,
      h('div', { class: 'row wrap-row' },
        p.is_current ? h('span', { class: 'badge-s on' }, t('playset.current')) : actionButton(ctx, {
          label: t('playset.make_current'), cls: 'btn small primary', detail: false,
          run: () => mutate('playsets/current', { playset_id: p.playset_id }),
          classify: () => ({ tier: 'recorded', labelKey: 'playset.now_current' }),
        }),
        h('span', { class: 'tiny dim' }, `${t('playset.revision')} ${p.revision}`),
        p.origin && p.origin.kind === 'launcher_import' ? h('span', { class: 'tiny dim' }, t('playset.imported_at', { when: p.origin.imported_at || '—' })) : null),
      h('div', { class: 'notice-line info' }, t('playset.order_note')),
      entries.length ? h('ol', { class: 'mod-list', 'aria-label': t('playset.mods') }, entries.map(rowFor))
        : stateBox('empty', null, t('playset.empty')),
      p.summary.blocking_count ? h('div', { class: 'notice-line alert' }, t('playset.blocking_note')) : null,
      addBlock(p),
      h('details', { class: 'more' }, h('summary', null, t('playset.manage')),
        h('div', { class: 'stack' },
          h('div', { class: 'row wrap-row' }, renameInput, rename),
          h('div', { class: 'row wrap-row' }, copyInput, copy),
          h('div', { class: 'row wrap-row' }, actionButton(ctx, {
            label: t('playset.delete'), confirmLabel: t('common.sure'), cls: 'btn small danger', detail: false,
            run: async () => { const r = await mutate(`playsets/${p.playset_id}/delete`, {}); if (r.ok) selectedId = null; return r; },
          }), h('span', { class: 'tiny dim' }, t('playset.delete_note'))))));
  }

  function addBlock(p) {
    const add = async (modId) => {
      const current = playsetsSlice().data?.playsets?.find(item => item.playset_id === p.playset_id);
      if (!current || !addableMods(catalog, current).some(mod => mod.mod_id === modId)) return;
      const r = await mutate(`playsets/${current.playset_id}/mods`, modsPayload(current, addOperation(modId)));
      if (!r.ok) ctx.flash(r.error.message);
    };
    if (!catalog) { loadCatalog(); return stateBox('loading', t('playset.loading_mods')); }
    if (catalog.error) return errorState(t, catalog.error, t('playset.mods_unavailable'));
    const results = h('ul', { class: 'add-list' });
    const summary = h('summary');
    const overLimit = h('p', { class: 'tiny dim' }, t('playset.add_limit', { n: ADD_LIST_LIMIT }));
    let resultsSignature;
    const fill = () => {
      const candidates = addableMods(catalog, p, addQuery);
      const signature = JSON.stringify(candidates);
      if (signature === resultsSignature) return;
      resultsSignature = signature;
      summary.textContent = ctx.plural('playset.add_mods', candidates.length);
      overLimit.hidden = candidates.length <= ADD_LIST_LIMIT;
      results.replaceChildren(...candidates.slice(0, ADD_LIST_LIMIT).map((m) => h('li', null,
      h('span', { class: `badge-s src-${m.source === 'steam' ? 'steam' : 'local'}` }, t(sourceKey(m.source))),
      h('span', { class: 'grow nm' }, m.name),
      m.status !== 'ok' ? h('span', { class: 'badge-s alert' }, t(`launch.mod.status.${m.status}`, { default: m.status })) : null,
      m.version_status === 'mismatch' ? h('span', { class: 'badge-s warn' }, t('launch.mod.version.mismatch')) : null,
      h('button', { type: 'button', class: 'btn small', on: { click: () => add(m.mod_id) } }, t('playset.add')))));
    };
    fill();
    return h('details', { class: 'more add-mods' }, summary,
      h('div', { class: 'stack' },
        h('div', { class: 'row wrap-row' },
          h('input', { type: 'search', value: addQuery, placeholder: t('playset.search_ph'), 'aria-label': t('playset.search'), on: { input: (e) => { addQuery = e.target.value; fill(); } } }),
          h('button', { type: 'button', class: 'btn small ghost', on: { click: () => { catalog = null; rerender(); } } }, t('playset.rescan'))),
        results,
        overLimit,
        (catalog.warnings || []).length ? h('div', { class: 'notice-line' }, catalog.warnings.join(' · ')) : null));
  }

  function dlcBlock() {
    if (!dlcLoad) { loadDlcLoad(); return block(t('playset.dlc_load'), null, stateBox('loading', t('state.loading'))); }
    if (dlcLoad.error) return block(t('playset.dlc_load'), null, errorState(t, dlcLoad.error));
    const last = dlcLoad.last_materialization;
    const backups = dlcLoad.backups || [];
    let forceOffer = false;
    const restore = (force) => actionButton(ctx, {
      label: force ? t('playset.restore_force') : t('playset.restore'), confirmLabel: t('common.sure'),
      cls: force ? 'btn small danger' : 'btn small', detail: false,
      disabled: backups.length ? null : t('playset.no_backup'),
      run: async () => {
        const r = localized(await api.post('playsets/dlc_load/restore', force ? { force: true } : {}));
        if (!r.ok && errorCode(r.error) === 'restore_conflict') { forceOffer = true; forceSlot.replaceChildren(restore(true)); }
        if (r.ok) { dlcLoad = null; setTimeout(rerender, 500); }
        return r;
      },
      classify: () => ({ tier: 'recorded', labelKey: 'playset.restored' }),
    });
    const forceSlot = h('span');
    return block(t('playset.dlc_load'), t('playset.dlc_load_desc'),
      last ? defList([
        [t('playset.dlc_playset'), last.playset_name],
        [t('playset.dlc_written'), last.written_at ? fmtAgo(last.written_at, Date.now(), t) : null],
        [t('playset.dlc_intact'), dlcLoad.intact === null ? null : dlcLoad.intact ? t('common.yes') : t('playset.dlc_changed')],
        [t('playset.dlc_mods'), String((last.content && last.content.enabled_mods || []).length)],
        [t('playset.dlc_path'), last.dlc_load_path],
      ]) : h('p', { class: 'small dim' }, t('playset.dlc_never')),
      h('div', { class: 'row wrap-row' }, restore(false), forceSlot,
        h('span', { class: 'tiny dim' }, backups.length ? ctx.plural('playset.backups', backups.length, { when: fmtAgo(backups[backups.length - 1].created_at, Date.now(), t) }) : t('playset.no_backup'))),
      forceOffer ? null : h('p', { class: 'tiny dim' }, t('playset.restore_note')));
  }

  async function openImport() {
    const body = h('div', { class: 'stack' }, stateBox('loading', t('playset.import_reading')));
    const picked = new Set();
    const foot = h('div', { class: 'row' });
    const dlg = modal(ctx, { title: t('playset.import_title'), body, actions: foot });
    const r = localized(await api.get('playsets/launcher', { timeoutMs: LONG }));
    if (!r.ok) {
      body.replaceChildren(stateBox(errorCode(r.error) === 'launcher_database_busy' ? 'warn' : 'error', t('playset.import_failed'), null, r.error.message),
        h('button', { type: 'button', class: 'btn small', on: { click: () => { dlg.close(); openImport(); } } }, t('playset.import_retry')));
      return;
    }
    const rows = r.data.playsets || [];
    if (!rows.length) { body.replaceChildren(stateBox('empty', null, t('playset.import_none'))); return; }
    rows.forEach((p) => picked.add(p.launcher_playset_id));
    mount(body,
      h('p', { class: 'small dim' }, t('playset.import_desc')),
      h('div', { class: 'recip' }, rows.map((p) => check(
        `${p.name}${p.is_active ? ` · ${t('playset.import_active')}` : ''} — ${t('playset.counts', { mods: p.mod_count, enabled: p.enabled_count })}`,
        true, (v) => { if (v) picked.add(p.launcher_playset_id); else picked.delete(p.launcher_playset_id); importAction?.refresh(); }))),
      rows.some((p) => p.disabled_dlc_count) ? h('div', { class: 'notice-line' }, t('playset.import_dlc_note')) : null);
    let makeCurrent = true;
    const importAction = actionButton(ctx, {
        label: t('playset.import_go'), cls: 'btn primary', detail: false,
        disabled: () => (picked.size ? null : t('playset.import_pick')),
        run: async () => {
          const res = await mutate('playsets/launcher', { launcher_playset_ids: [...picked], make_active_current: makeCurrent });
          if (res.ok) { selectedId = res.data.current_playset_id || (res.data.imported[0] || {}).playset_id || selectedId; setTimeout(() => dlg.close(), 900); }
          return res;
        },
        classify: (d) => ({ tier: 'recorded', labelKey: 'playset.imported', note: d && d.warnings && d.warnings.length ? d.warnings.join(' · ') : null }),
      });
    foot.replaceChildren(check(t('playset.import_make_current'), makeCurrent, (v) => { makeCurrent = v; }), importAction);
  }

  function playsets() {
    const slice = playsetsSlice();
    if (!slice.data) return [slice.error ? errorState(t, slice.error, t('playset.unavailable')) : stateBox('loading', t('state.loading'))];
    return [listBlock(slice.data), editorBlock(slice.data), dlcBlock()];
  }

  return {
    renderLaunch,
    playsets,
    followLaunch,
    onShow(section) {
      if (section === 'launch') { preflight = null; loadPreflight(); }
      if (section === 'playsets') { catalog = null; dlcLoad = null; }
    },
    // Store slices that can change a visible section, and the part of them it shows. Polls
    // re-render only when that part changed, so armed confirmations and result lines survive.
    watches: {
      launch: { keys: ['status', 'launch', 'playsets'], signature: () => JSON.stringify([planningMode(statusData()), campaignBinding(statusData()), guardView(launchData(), statusData()), statusData()?.rules_index, definitionSelfcheck(statusData()), launchData(), playsetsSlice().data, playsetsSlice().error]) },
      playsets: { keys: ['playsets'], signature: () => JSON.stringify([playsetsSlice().data, playsetsSlice().error]) },
    },
  };
}

// Crown chip shown while the session is in read-only planning mode.
// Crown chip while the game plays another campaign; takes the place of the read-only chip.
export function campaignChip(t, status) {
  const b = campaignMismatch(status);
  if (!b) return null;
  return { label: t('launch.campaign.chip'), meta: t('launch.campaign.chip_meta', { campaign: b.actual.campaign_name || b.actual.campaign, empire: b.actual.empire_name || '—' }),
    title: t('launch.campaign.writes_off'), lamp: 'alert' };
}

export function modeChip(t, status) {
  const mode = planningMode(status);
  if (!mode || mode.mode !== 'read_only_planning') return null;
  const code = reasonCode(mode.reason_code);
  return { label: t('launch.chip'), meta: code ? t(`launch.reason.${code}`) : t('launch.mode.read_only'), title: code ? t(`launch.next.${code}`) : '' };
}
