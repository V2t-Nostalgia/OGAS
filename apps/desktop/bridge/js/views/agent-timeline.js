// One continuous minister conversation as a live timeline: the player's messages,
// streamed reasoning, streamed replies, tool calls as they run and finish, and the
// quiet marks of what happened to a turn. Rendering is keyed reconciliation over
// `roleState.entries`: an item's node is created once and only its text and status
// update in place while it streams, so nothing flickers or replays.

import { observationPanel } from './observation-panel.js';
import { messageBody } from './message.js';
import { h, patchList } from '../core/dom.js';
import { fmtAgo } from '../core/format.js';
import { errorState, jsonBlock, lamp } from './ui.js';

function summarizeArguments(argumentsJson) {
  if (!argumentsJson) return '';
  try {
    const parsed = JSON.parse(argumentsJson);
    const parts = Object.entries(parsed).filter(([, v]) => v !== null && v !== undefined && v !== '').slice(0, 3)
      .map(([key, value]) => `${key}: ${typeof value === 'object' ? JSON.stringify(value) : String(value)}`.slice(0, 48));
    return parts.join(' · ');
  } catch {
    return String(argumentsJson).slice(0, 80);
  }
}

function parseJson(text) {
  try { return JSON.parse(text); } catch { return text; }
}

// A failed tool says why in one line: its own error text when it gave one.
function failureText(result) {
  const parsed = parseJson(result);
  return parsed && typeof parsed === 'object' && typeof parsed.error === 'string' ? parsed.error : String(result || '');
}

// The clock ticker refreshes tool durations and relative times in place.
export function refreshTimelineClocks(list, t) {
  const now = Date.now();
  for (const span of list.querySelectorAll('[data-at]')) {
    span.textContent = fmtAgo(span.getAttribute('data-at'), now, t);
  }
  for (const span of list.querySelectorAll('[data-since]')) {
    const started = Date.parse(span.getAttribute('data-since') || '');
    if (Number.isNaN(started)) continue;
    span.textContent = t('chat.tool.seconds', { n: Math.max(0, Math.round((now - started) / 1000)) });
  }
}

export function timelineRows({ t, entries, echo, queued, onSendNow, introKey, loaded, loading, error, now = () => Date.now() }) {
  const rows = [];
  if (error && !loaded) {
    rows.push({ key: `setup:error:${error.kind}:${error.message}`, create: () => errorState(t, error, t('chat.history_unavailable')) });
  } else if (!loaded && loading) {
    rows.push({ key: 'setup:loading', create: () => h('div', { class: 'state loading', role: 'status' }, h('div', null, t('chat.loading'))) });
  } else if (!entries.length && !echo) {
    rows.push({ key: `setup:empty:${introKey}`, create: () => h('div', { class: 'chat-empty' },
      h('p', null, t(introKey || 'chat.intro.generic', { default: t('chat.intro.generic') }))) });
  }

  for (const entry of entries) {
    if (entry.item) rows.push(itemRow(t, entry, now));
    else if (entry.event) rows.push(markRow(t, entry));
  }
  // Inputs waiting for their turn are part of the timeline, after what already ran.
  for (const input of queued || []) {
    if (input.kind === 'wake') continue; // background wake-ups surface when they actually write to the timeline
    rows.push({
      key: `queued:${input.input_id}`,
      create: () => h('div', { class: 'tl-queued', role: 'status' },
        lamp('working'), h('span', { class: 'txt ellipsis' }, input.text), h('span', { class: 'tag tiny dim' }, t('chat.queued')),
        h('button', { type: 'button', class: 'btn small ghost', title: t('chat.send_now.title'),
          on: { click: (event) => { event.currentTarget.disabled = true; onSendNow(input.input_id); } } }, t('chat.send_now'))),
    });
  }
  // The echo covers the post in flight, before the input lands in the queue.
  if (echo) {
    rows.push({
      key: 'echo:live',
      create: () => h('article', { class: 'msg user local' },
        h('div', { class: 'who' }, h('span', null, t('chat.you')), h('span', { class: 'num' }, echo.error ? t('state.refused') : t('chat.sending'))),
        h('div', { class: 'body' }, echo.text),
        echo.error ? h('div', { class: 'tiny dim msg-delivery', role: 'alert' }, echo.error.message) : null),
      refresh(node) {
        const who = node.querySelector('.who .num');
        if (who) who.textContent = echo.error ? t('state.refused') : t('chat.sending');
        let delivery = node.querySelector('.msg-delivery');
        if (echo.error && !delivery) {
          delivery = h('div', { class: 'tiny dim msg-delivery', role: 'alert' }, echo.error.message);
          node.appendChild(delivery);
        } else if (delivery) delivery.textContent = echo.error ? echo.error.message : '';
      },
    });
  }
  return rows;
}

function itemRow(t, entry, now) {
  const item = entry.item;
  switch (item.item_type) {
    case 'user_message':
      if (item.kind === 'wake') {
        return { key: entry.key, create: () => h('div', { class: 'tl-wake', role: 'note' }, h('span', { class: 'rule' }), h('span', { class: 'tiny dim' }, t('chat.wake')), h('span', { class: 'rule' })) };
      }
      return {
        key: entry.key,
        create: () => h('article', { class: 'msg user' },
          h('div', { class: 'who' }, h('span', null, t('chat.you')), timeSpan(item.at, t, now)),
          h('div', { class: 'body' }, item.text)),
        refresh(node) { patchTime(node, item.at); },
      };
    case 'agent_message':
      return {
        key: entry.key,
        create: () => {
          const el = h('article', { class: `msg assistant${entry.streaming ? ' streaming' : ''}` },
            h('div', { class: 'who' }, h('span', { class: 'dim' }, timeOnly(item.at, t, now))),
            messageBody(item.text || '', entry.streaming),
            endMarkNode(t, entry.endMark));
          return el;
        },
        refresh(node) { refreshAgent(node, t, entry); },
      };
    case 'reasoning':
      return {
        key: entry.key,
        create: () => reasoningNode(t, entry, now),
        refresh(node) { refreshReasoning(node, t, entry); },
      };
    case 'tool_call':
      return {
        // Completion changes the key: patchList swaps the node wholesale exactly
        // once, when the result arrives, so the verdict and details are fresh.
        key: `${entry.key}:${Object.hasOwn(item, 'ok') ? 'done' : 'wip'}`,
        create: () => toolNode(t, entry, now),
        refresh() {},
      };
    default:
      return { key: entry.key, create: () => h('div') };
  }
}

function timeOnly(at, t, now) {
  return at ? h('span', { class: 'num', 'data-at': at }, fmtAgo(at, now(), t)) : null;
}
function timeSpan(at, t, now) { return timeOnly(at, t, now); }
function patchTime(node, at) {
  const span = node.querySelector('[data-at]');
  if (span && at && span.getAttribute('data-at') !== String(at)) span.setAttribute('data-at', at);
}

function endMarkNode(t, mark) {
  if (!mark) return null;
  if (mark.type === 'turn.failed') {
    return h('div', { class: 'turn-end failed', role: 'alert' },
      h('span', { class: 'tiny' }, t('chat.turn_failed')),
      mark.error ? h('div', { class: 'verbatim tiny' }, mark.error) : null);
  }
  if (mark.type === 'turn.interrupted') return h('div', { class: 'turn-end interrupted', role: 'status' }, t('chat.interrupted'));
  return null;
}

function refreshAgent(node, t, entry) {
  const body = node.querySelector('.body');
  if (body) messageBody(entry.item.text || '', entry.streaming, body);
  node.classList.toggle('streaming', !!entry.streaming);
  node.classList.toggle('partial', !!entry.item.partial);
  // The end mark appears once when the turn ends; it never moves afterwards.
  const existing = node.querySelector('.turn-end');
  if (entry.endMark && !existing) {
    const mark = endMarkNode(t, entry.endMark);
    if (mark) node.appendChild(mark);
  }
}

function reasoningNode(t, entry, now) {
  const details = h('details', { class: `tl-reasoning${entry.streaming ? ' streaming' : ''}`, open: !!entry.streaming },
    h('summary', null,
      entry.streaming ? lamp('working') : null,
      h('span', { class: 'tiny' }, t('chat.reasoning'))),
    h('div', { class: 'reasoning-body' }, entry.item.text || ''));
  // Once the reader opens or closes it by hand, it stays the way they left it.
  details.querySelector('summary').addEventListener('click', () => { details.__touched = true; });
  return details;
}

function refreshReasoning(node, t, entry) {
  const body = node.querySelector('.reasoning-body');
  if (body && body.textContent !== (entry.item.text || '')) body.textContent = entry.item.text || '';
  const wasStreaming = node.classList.contains('streaming');
  node.classList.toggle('streaming', !!entry.streaming);
  // Open while it streams; when the stream ends it folds into one line.
  if (!node.__touched) {
    if (entry.streaming) node.open = true;
    else if (wasStreaming) node.open = false;
  }
  const summaryLamp = node.querySelector('summary .lamp');
  if (!entry.streaming && summaryLamp) summaryLamp.remove();
}

function toolNode(t, entry, now) {
  const item = entry.item;
  const running = !Object.hasOwn(item, 'ok');
  const summary = summarizeArguments(item.arguments);
  const at = item.at || new Date(now()).toISOString();
  const cls = `tl-tool${running ? ' running' : item.ok ? ' ok' : ' failed'}`;
  const details = h('details', { class: cls, open: !running && item.ok === false },
    h('summary', null,
      running ? lamp('working') : lamp(item.ok ? 'ok' : 'error'),
      h('span', { class: 'mono tool-name' }, item.name || ''),
      summary ? h('span', { class: 'tiny dim ellipsis tool-args' }, summary) : null,
      h('span', { class: 'grow' }),
      running
        ? h('span', { class: 'tiny dim num', 'data-since': at }, t('chat.tool.seconds', { n: 0 }))
        : h('span', { class: 'tiny dim num' }, [item.ok ? t('chat.tool.ok') : t('chat.tool.failed'),
            Number.isFinite(item.seconds) ? t('chat.tool.seconds', { n: Math.max(0, Math.round(item.seconds)) }) : null].filter(Boolean).join(' · '))));
  // Most tool calls stay folded. Build the report and original JSON on first open.
  function expand() {
    if (!details.open) return;
    details.removeEventListener('toggle', expand);
    const result = item.ok ? parseJson(item.result) : null;
    const panel = item.ok && observationPanel(t, item, result);
    details.appendChild(h('div', { class: 'tool-detail' },
      !running && item.ok === false && item.result ? h('div', { class: 'verbatim small tool-error', role: 'alert' }, failureText(item.result)) : null,
      panel || null,
      h('div', { class: 'label tiny' }, t('chat.tool.arguments')),
      jsonBlock(parseJson(item.arguments || '{}')),
      item.ok === true && item.result !== undefined ? [
        panel ? h('details', {class:'obs-raw'},
          h('summary', {class:'label tiny'}, t('obs.raw')), jsonBlock(result)) :
          [h('div', { class: 'label tiny' }, t('chat.tool.result')), jsonBlock(result)],
        Number.isFinite(item.result_chars) && item.result_chars > String(item.result || '').length
          ? h('div', { class: 'tiny dim' }, t('chat.tool.chars', { n: item.result_chars })) : null,
      ] : null));
  }
  if (details.open) expand();
  else details.addEventListener('toggle', expand);
  return details;
}

function markRow(t, entry) {
  const event = entry.event;
  if (!event) return { key: entry.key, create: () => h('div') };
  switch (event.type) {
    case 'turn.retrying':
      return {
        key: entry.key,
        create: () => h('div', { class: 'tl-mark retrying', role: 'status' },
          lamp('working'), h('span', { class: 'tiny' }, t('chat.retrying', { seconds: event.delay_seconds })),
          event.error ? h('span', { class: 'tiny dim ellipsis' }, event.error) : null),
      };
    case 'turn.failed':
      return {
        key: entry.key,
        create: () => h('div', { class: 'tl-mark turn-end failed', role: 'alert' },
          h('span', { class: 'tiny' }, t('chat.turn_failed')),
          event.error ? h('div', { class: 'verbatim tiny' }, event.error) : null),
      };
    case 'turn.interrupted':
      return { key: entry.key, create: () => h('div', { class: 'tl-mark turn-end interrupted', role: 'status' }, t('chat.interrupted')) };
    case 'review.handoff':
      return { key: entry.key, create: () => h('div', { class: 'tl-wake', role: 'note' },
        h('span', { class: 'rule' }), h('span', { class: 'tiny dim' }, t('chat.handoff')), h('span', { class: 'rule' })) };
    case 'context.compacted':
      return { key: entry.key, create: () => h('div', { class: 'tl-wake compacted', role: 'note' }, h('span', { class: 'rule' }), h('span', { class: 'tiny dim' }, t('chat.compacted')), h('span', { class: 'rule' })) };
    default:
      return { key: entry.key, create: () => h('div') };
  }
}

// Render one role's state into `list` (a role="log" container). Returns whether rows changed.
export function renderTimeline(list, options) {
  return patchList(list, timelineRows(options), 'timeline');
}
