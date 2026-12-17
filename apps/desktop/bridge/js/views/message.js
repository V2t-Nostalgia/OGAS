import { h } from '../core/dom.js';

function inline(text) {
  return text.split(/(\*\*[^*]+\*\*|`[^`]+`)/g).map((s, i) =>
    i % 2 === 0 ? s : s.startsWith('`') ? h('code', null, s.slice(1,-1)) : h('strong', null, s.slice(2,-2)));
}

export function messageBody(text, streaming, el = h('div', { class: 'body' })) {
  if (el.source === text && el.streaming === streaming) return el;
  el.source = text;
  el.streaming = streaming;
  if (streaming) { el.textContent = text; return el; }
  const blocks = [];
  let code = null, list = null;
  for (const line of text.split(/\r?\n/)) {
    if (/^\s*```/.test(line)) {
      if (code) { blocks.push(h('pre', null, code.join('\n'))); code = null; }
      else code = [];
      list = null;
      continue;
    }
    if (code) { code.push(line); continue; }
    const bullet = line.match(/^\s*([-*+] |\d+[.)] )(.+)/);
    if (bullet) {
      const tag = /^\d/.test(bullet[1]) ? 'ol' : 'ul';
      if (list?.localName !== tag) {
        list = h(tag, tag === 'ol' ? { start: parseInt(bullet[1],10) } : {});
        blocks.push(list);
      }
      list.append(h('li', null, inline(bullet[2])));
      continue;
    }
    list = null;
    const title = line.match(/^(#{1,6})\s+(.+)/);
    if (title) blocks.push(h('h'+title[1].length, null, inline(title[2])));
    else if (/^(\[|\d{4}[-.]\d\d|\s{4})/.test(line)) blocks.push(h('div', null, line));
    else blocks.push(h('div', null, line ? inline(line) : h('br')));
  }
  if (code) blocks.push(h('pre', null, code.join('\n')));
  el.replaceChildren(...blocks);
  return el;
}
