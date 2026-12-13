"""Saved job rules linked to one visible colony; raw quantities retain their units."""
from iag.stellaris.game_knowledge import parse_clausewitz


def saved_job_rules(colony_block: str, pop_jobs: dict) -> dict:
    colony = dict(parse_clausewitz(colony_block, preserve_anonymous=True))
    favorites = colony.get('favorite_jobs')
    jobs = []
    for key, value in colony.get('pop_jobs', []):
        if key != '__value__':
            continue
        job_id = int(value)
        block = pop_jobs.get(job_id)
        if not block:
            continue
        job = dict(parse_clausewitz(block, preserve_anonymous=True))
        jobs.append({'job_id': job_id, 'type': job.get('type'),
                     'workforce_limit_raw': job.get('workforce_limit'),
                     'automated_workforce_limit_raw': job.get('automated_workforce_limit'),
                     'automated_workforce_raw': job.get('automated_workforce')})
    return {'source': 'save',
            'favorite_jobs': None if favorites is None else [
                {'category': category, 'job_type': job_type} for category, job_type in favorites],
            'jobs': jobs}
