// Translate the fixed diagnostics emitted by Harness grounding. Model prose is
// kept verbatim. IDs and definition keys are evidence parameters.
export function groundingText(t, error) {
  const text = String(error).replace(/^(?:references|action\.arguments\.\w+|claims\[\d+\]): /, '');
  const kind = (name) => t(`grounding.kind.${name.replace(/_id$/, '')}`);
  const value = (raw) => raw.replace(/^(['"])(.*)\1$/, '$2');
  let match;
  if ((match = /^(technology|building|district|zone) (.+) was absent from this observation and its matching rules$/.exec(text))) {
    return t('grounding.definition', { kind: kind(match[1]), value: value(match[2]) });
  }
  if ((match = /^(colony|planet|fleet|system|zone_id|district_id) (.+) is not an observed ID of that kind in this role$/.exec(text))) {
    return t('grounding.identity', { kind: kind(match[1]), value: value(match[2]) });
  }
  if ((match = /^(technology|building|district|zone) requires an exact definition key$/.exec(text))) {
    return t('grounding.exact_key', { kind: kind(match[1]) });
  }
  if ((match = /^hyperlane (.+) is absent from this role's observed graph$|^(\d+ → \d+) is not an observed hyperlane$/.exec(text))) {
    return t('grounding.hyperlane', { value: match[1] || match[2] });
  }
  if ((match = /^(colony|district_id|zone_id) (\d+) belongs to planet (\d+)$/.exec(text))) {
    return t('grounding.ownership', { kind: kind(match[1]), value: match[2], planet: match[3] });
  }
  if ((match = /^fleet (\d+) is not observed in system (\d+)$/.exec(text))) {
    return t('grounding.fleet_location', { fleet: match[1], system: match[2] });
  }
  if ((match = /^fleet (\d+) is not an observed controlled mobile fleet$/.exec(text))) {
    return t('grounding.fleet_control', { fleet: match[1] });
  }
  if ((match = /^dependency (.+) is ungrounded$/.exec(text))) return t('grounding.dependency', { task: match[1] });
  if (/^[a-z_]+: select an instance_id returned by this role's current Native query$/.test(text)) return t('grounding.offer');
  if (/^[a-z_]+: duplicate target in this plan; keep one task per current offer$/.test(text)) return t('grounding.duplicate');
  if ((match = /^(full_employment|neighboring_country|agreement_presence) subject (\S+) (has no corresponding observation in this role|must use value (None|True|False) from .+)$/.exec(text))) {
    const claim = t(`grounding.claim.${match[1]}`, { subject: match[2] });
    if (!match[4]) return t('grounding.claim_missing', { claim });
    const expected = t(({ None: 'common.unknown', True: 'common.yes', False: 'common.no' })[match[4]]);
    return t('grounding.claim_mismatch', { claim, expected });
  }
  if (/^source: /.test(text)) return t('grounding.claim_source');
  if (text.includes('keep the observed current selection or start an exact listed candidate in an empty slot')) return t('grounding.research_choice');
  if (text.startsWith('choose an exact (colony_id, planet_id, zone_id, building_key) from saved_building_candidates')) return t('grounding.building_choice');
  if ((match = /^zone (\d+) has no open capacity after prior tasks$/.exec(text))) return t('grounding.zone_full', { zone: match[1] });
  if ((match = /^(?:planet|empire)_remaining exhausted for (.+) by earlier tasks$/.exec(text))) {
    return t('grounding.building_limit', { building: match[1] });
  }
  return t('grounding.invalid');
}

// The persisted chat envelope stores strings. T-095 appends its diagnostics as
// a fixed terminal paragraph; plans and the current job provide structured rows.
export function savedReply(text, role) {
  const holdPrefix = 'Department execution is paused. ';
  if (text.startsWith(holdPrefix)) return { hold: text.slice(holdPrefix.length), text: '' };
  if (role === 'supreme_leader') {
    const omission = /(?:^|\n\n)(?:有 (\d+) 句未通过证据核查，已省略。详情见本条回复的审计记录。|(\d+) sentences? (?:was|were) omitted because (?:it|they) did not pass the evidence checks\. See the reply audit for details\.)$/.exec(text);
    if (omission) return { text: text.slice(0, omission.index), omitted: Number(omission[1] || omission[2]) };
  }
  const marker = '\n\n未落地 · ';
  const start = text.lastIndexOf(marker);
  if (start < 0) return { text };
  const suffix = text.slice(start + marker.length);
  if (role === 'supreme_leader') return { text: text.slice(0, start), claims: [{ errors: suffix.split(' | ') }] };
  const tasks = suffix.split('\n未落地 · ').map((line) => {
    const separator = line.indexOf(' — ');
    return separator < 0 ? null : { title: line.slice(0, separator), errors: line.slice(separator + 3).split(' | ') };
  });
  return tasks.every(Boolean) ? { text: text.slice(0, start), tasks } : { text };
}
