from iag.stellaris.state.extract_game_state import colony_metrics
from iag.stellaris.state.population_jobs import saved_job_rules


def test_visible_colony_rules_include_inactive_linked_jobs_without_native_scaling():
    colony = '''name="escaped \\" } # literal" # comment }
favorite_jobs={ specialist=engineer }
pop_jobs={ 7 8 }
'''
    jobs = {7: 'type="engineer"\nworkforce_limit=190\nautomated_workforce_limit=199\nautomated_workforce=0\nmax_workforce=0',
            8: 'type="civilian"\nworkforce_limit=-1\nmax_workforce=0',
            99: 'type="foreign"\nworkforce_limit=999'}
    metrics = colony_metrics(colony, jobs)
    assert metrics['active_jobs'] == []
    assert metrics['job_rules'] == {
        'source': 'save', 'favorite_jobs': [{'category': 'specialist', 'job_type': 'engineer'}],
        'jobs': [{'job_id': 7, 'type': 'engineer', 'workforce_limit_raw': '190',
                  'automated_workforce_limit_raw': '199', 'automated_workforce_raw': '0'},
                 {'job_id': 8, 'type': 'civilian', 'workforce_limit_raw': '-1',
                  'automated_workforce_limit_raw': None, 'automated_workforce_raw': None}]}


def test_missing_favorites_remain_distinct_from_explicit_empty_saved_rule():
    assert saved_job_rules('pop_jobs={}', {}) == {'source': 'save', 'favorite_jobs': None, 'jobs': []}
    assert saved_job_rules('favorite_jobs={}', {}) == {'source': 'save', 'favorite_jobs': [], 'jobs': []}
