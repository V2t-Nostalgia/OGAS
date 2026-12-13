from iag.platform.revalidation_feedback import classify
from iag.harness.planner import correction_context


def test_date_failure_is_separate_from_game_rejection_and_resource_shortfall():
    assert classify('A same-date, same-country 4.6.0 department save is required',native=False)=={
        'kind':'platform_timing','condition_to_recheck':'current_same_country_paused_save'}
    assert classify('current predicate false',native=True)=={'kind':'engine_rejection'}
    missing=classify('\x11RLacking\x11! \x11R\x13minerals|1 350\x11!',native=True)
    assert missing=={'kind':'resource_shortfall','resource_shortfalls':{'minerals':350.0},'notify_department':'economy'}
    assert classify('price unknown',native=False)=={'kind':'platform_preparation'}
    row={'expected':'build_ship','evidence':{'revalidation_feedback':{
        'kind':'platform_timing','reason':'same-date save required','target':{'design_id':10}}}}
    assert correction_context([row])==[{'action_type':'build_ship','outcome':'platform_timing',
        'error':'same-date save required','parameters':{'design_id':10},'revalidation_feedback':row['evidence']['revalidation_feedback']}]
