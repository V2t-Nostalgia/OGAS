from itertools import islice

from iag.stellaris.execution.empire_remainder_t378 import hire_probes


def test_many_ships_do_not_starve_other_saved_posts_or_pool_leaders():
    pool = [(16777324, "official"), (33554540, "scientist"), (50331756, "commander")]
    destinations = [("ship", identity) for identity in range(80)]
    destinations += [("colony", 3221225472), ("council_position", 16777217)]
    first_window = list(islice(hire_probes(pool, destinations), 64))
    assert {row["leader_id"] for row in first_window} == {item[0] for item in pool}
    assert {(row["destination_type"], row["destination_id"]) for row in first_window} >= {
        ("colony", 3221225472), ("council_position", 16777217)}
    assert all(row["reset_cooldown"] is True for row in first_window)


def test_complete_probe_set_is_preserved_without_duplicates_or_eligibility_guesses():
    pool = [(16777324, "official"), (33554540, "scientist")]
    destinations = [("ship", 3), ("colony", 33), ("colony", 39)]
    probes = list(hire_probes(pool, destinations))
    assert len(probes) == 6
    assert {(row["leader_id"], row["destination_type"], row["destination_id"])
            for row in probes} == {
        (leader, kind, destination) for leader, _ in pool
        for kind, destination in destinations}


def test_empty_saved_pool_or_destination_does_not_invent_candidates():
    assert list(hire_probes([], [("colony", 33)])) == []
    assert list(hire_probes([(16777324, "official")], [])) == []
