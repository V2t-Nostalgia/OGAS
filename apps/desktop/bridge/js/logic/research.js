// Values come from the research semantics contract, never from queue dates.
export function researchDisplay(field) {
  const status = ['selected', 'empty'].includes(field.slot_status) ? field.slot_status : 'unknown';
  const raw = field.current?.progress_points;
  return {
    status,
    technology: status === 'selected' ? field.current?.technology_id ?? null : null,
    progress: field.progress_quality === 'observed' && typeof raw === 'number' && Number.isFinite(raw) ? raw : null,
    quality: field.progress_quality || 'unknown',
    reserve: typeof field.stored_research_points === 'number' ? field.stored_research_points : null,
    started: field.selection_started_at ?? null,
  };
}
