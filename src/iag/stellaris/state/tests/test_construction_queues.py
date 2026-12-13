import zipfile

import pytest

from iag.stellaris.execution.construction_search import annotate_queue_context, present_search
from iag.stellaris.state.construction_queues import construction_queue_context, save_construction_queue_context


def _item(ident, payer, building, colony, progress=0):
    return (f"\n\t\t\t{ident}=\n\t\t\t{{\n\t\t\t\tqueue=1749\n\t\t\t\tpaying_country={payer}\n\t\t\t\tprogress={progress}\n"
            f"\t\t\t\tprogress_needed=360\n\t\t\t\tbuildable_planet_building=\n\t\t\t\t{{\n"
            f"\t\t\t\t\tbuilding=\"{building}\"\n\t\t\t\t\tplanet={colony}\n\t\t\t\t\tzone=2\n\t\t\t\t}}\n\t\t\t}}")


# Shape of T-040's final save: four test buildings queued on colony 0 behind other items.
GAMESTATE = ('date="2393.05.17"\nconstruction=\n{\n\tqueue_mgr=\n\t{\n\t}\n\titem_mgr=\n\t{\n\t\titems=\n\t\t{'
             '\n\t\t\t67108864=none'
             + _item(1, 0, 'building_bureaucratic_1', 0, 190.57)
             + ''.join(_item(10 + i, 0, 'building_ogas_test_fast_research', 0) for i in range(4))
             + _item(20, 0, 'building_research_lab_1', 64)
             + _item(30, 16777220, 'building_ogas_test_fast_research', 77)
             + '\n\t\t\t40=\n\t\t\t{\n\t\t\t\tqueue=9\n\t\t\t\tpaying_country=0\n\t\t\t\tbuildable_starbase_upgrade=\n\t\t\t\t{\n\t\t\t\t}\n\t\t\t}'
             + '\n\t\t}\n\t}\n}\n')


def test_queue_counts_are_per_colony_and_country_only():
    context = construction_queue_context(GAMESTATE, 0)
    assert context == {
        0: {'queued_items': 5, 'queued_by_building': {'building_bureaucratic_1': 1, 'building_ogas_test_fast_research': 4}},
        64: {'queued_items': 1, 'queued_by_building': {'building_research_lab_1': 1}},
    }
    assert construction_queue_context(GAMESTATE, 16777220) == {
        77: {'queued_items': 1, 'queued_by_building': {'building_ogas_test_fast_research': 1}}}


def test_missing_construction_section_fails_instead_of_reporting_empty_queues():
    with pytest.raises(ValueError, match='construction'):
        construction_queue_context('date="2393.05.17"\n', 0)


def test_save_context_records_source_and_time_basis(tmp_path):
    save = tmp_path / 'autosave.sav'
    with zipfile.ZipFile(save, 'w') as archive:
        archive.writestr('gamestate', GAMESTATE)
    context = save_construction_queue_context(save, 0)
    assert context['source'] == 'synchronized_save_construction_item_mgr'
    assert context['observed_game_date'] == '2393.05.17' and context['save_path'] == str(save)


def test_offers_gain_queue_fields_without_changing_existing_ones():
    context = {'source': 'synchronized_save_construction_item_mgr', 'observed_game_date': '2393.05.17',
               'colonies': construction_queue_context(GAMESTATE, 0)}
    rows = [{'building': 'building_ogas_test_fast_research', 'colony': 0, 'zone': 2, 'instance_id': 'a' * 32, 'effects': []},
            {'building': 'building_ogas_test_fast_research', 'colony': 90, 'zone': 191, 'instance_id': 'b' * 32, 'effects': []}]
    result = {'status': 'observed', 'instances': [dict(r) for r in rows], 'coverage': {}}
    annotate_queue_context(result, context)
    for before, after in zip(rows, result['instances'], strict=True):
        assert {k: after[k] for k in before} == before
    assert result['instances'][0]['target_colony_queue'] == {
        'queued_items': 5, 'same_building_queued': 4, 'source': 'synchronized_save_construction_item_mgr',
        'observed_game_date': '2393.05.17', 'estimated_start': None}
    assert result['instances'][1]['target_colony_queue']['queued_items'] == 0
    public = present_search(result, 'Q')
    assert public['instances'][0]['target_colony_queue']['same_building_queued'] == 4
    assert 'observed_game_date' in public['semantics']['target_colony_queue']
    assert public['queue_context']['observed_game_date'] == '2393.05.17'


def test_without_queue_observation_offers_are_unchanged():
    result = {'status': 'observed', 'instances': [{'building': 'b', 'colony': 0, 'effects': []}], 'coverage': {}}
    assert annotate_queue_context(result, None) == result
    assert 'target_colony_queue' not in present_search(result, 'Q')['semantics']
