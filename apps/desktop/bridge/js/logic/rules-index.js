import { fmtNumber } from '../core/format.js';

const STAGES = {
  queued: 'rules.index.queued', scanning: 'rules.index.scanning',
  checking_cache: 'rules.index.checking', loading_prebuilt: 'rules.index.prebuilt',
  building: 'rules.index.building', indexing: 'rules.index.indexing', writing: 'rules.index.writing',
  failed: 'rules.index.failed', degraded: 'rules.index.degraded',
};

const PARSER_RECOVERY = {
  rules_parser_build_timeout: 'rules.index.recovery_parser_timeout',
  rules_parser_build_failed: 'rules.index.recovery_parser_failed',
  rules_parser_start_failed: 'rules.index.recovery_parser_start',
  rules_parser_unavailable: 'rules.index.recovery_parser_missing',
  content_path_outside_layer: 'rules.index.recovery_linked',
};

export function rulesIndexBlocksPlans(index) {
  return Object.hasOwn(STAGES, index?.stage) && index.stage !== 'degraded';
}

export function rulesIndexPresentation(t, index) {
  if (!Object.hasOwn(STAGES, index?.stage)) return null;
  const hasCount = Number.isInteger(index.processed_files) && Number.isInteger(index.total_files);
  const count = value => fmtNumber(value, { compact: false });
  return {
    title: t(STAGES[index.stage]),
    counts: hasCount ? t('rules.index.files', { n: count(index.processed_files), total: count(index.total_files) }) : null,
    eta: index.stage === 'building' && Number.isFinite(index.eta_seconds)
      ? t('rules.index.eta', { seconds: fmtNumber(index.eta_seconds) }) : null,
    fraction: hasCount && index.total_files > 0 ? index.processed_files / index.total_files : null,
    detail: t(index.stage === 'degraded' ? 'rules.index.partial' : index.stage === 'failed' ? 'rules.index.failure' : 'rules.index.available'),
    recovery: index.stage === 'failed' ? t(PARSER_RECOVERY[index.error_code] || 'rules.index.recovery') : null,
  };
}
