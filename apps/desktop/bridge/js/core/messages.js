// Only explicit backend presentation descriptors are translated. Game names,
// diplomatic documents, model text and untagged diagnostics remain verbatim.
export function messageText(t, descriptor, fallback = '') {
  if (!t || !descriptor || typeof descriptor.key !== 'string') return fallback;
  const params = Object.fromEntries(Object.entries(descriptor.params || {}).map(([key, value]) =>
    [key, parameterText(t, value)]));
  return t(descriptor.key, { ...params, default: fallback });
}

function parameterText(t, value) {
  if (Array.isArray(value)) return value.map(item => parameterText(t, item)).join(' / ');
  return value && typeof value === 'object' && typeof value.key === 'string' ? messageText(t, value, value.key) : value;
}

export function localizePresentation(value, t) {
  if (!value || typeof value !== 'object' || !t) return value;
  if (Array.isArray(value)) return value.map(item => localizePresentation(item, t));
  const out = Object.fromEntries(Object.entries(value).map(([key, item]) =>
    [key, key === '_messages' ? item : localizePresentation(item, t)]));
  for (const [field, descriptor] of Object.entries(value._messages || {})) {
    if (Object.hasOwn(value, field) && typeof value[field] === 'string') out[field] = messageText(t, descriptor, value[field]);
  }
  return out;
}
