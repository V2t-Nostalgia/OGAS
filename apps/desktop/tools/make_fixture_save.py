"""Write a clearly labelled SYNTHETIC Stellaris save for bridge development.

The file is a structurally ordinary save (zip with ``meta`` and ``gamestate``)
so that the real OGAS observation parsers, fog-of-war filter and projections
process it exactly as they process a real game. It is not a real campaign and
must never be presented as one: the empire, campaign and file names say so.

    python apps/desktop/tools/make_fixture_save.py OUT_DIR [--date 2231.04.12] [--war]
"""

from __future__ import annotations

import argparse
import math
import random
import zipfile
from pathlib import Path

CAMPAIGN = "ogas_synthetic_fixture"
PLAYER = 0
EMPIRES = {
    0: "Synthetic Fixture Concord",
    1: "Vael Directorate (fixture)",
    2: "Korrath Hegemony (fixture)",
    3: "Lumen Accord (fixture)",
    4: "Ossuary Combine (fixture)",
    5: "Thessaly Union (fixture)",
}
FALLEN = {6: "Elder Custodians (fixture)"}
STAR_CLASSES = ["sc_g", "sc_k", "sc_m", "sc_f", "sc_a", "sc_b", "sc_binary_1", "sc_m_giant", "sc_black_hole", "sc_neutron_star", "sc_pulsar"]
SYLLABLES = ["ka", "ro", "vel", "an", "tis", "mor", "eth", "ul", "zan", "qui", "dra", "sol", "nex", "ira", "pho", "lys"]
NONE = 4294967295


def system_name(rng: random.Random) -> str:
    return "".join(rng.choice(SYLLABLES) for _ in range(rng.randint(2, 3))).capitalize()


def build(date: str, war: bool, seed: int = 1847) -> tuple[str, str]:
    rng = random.Random(seed)
    systems = []
    for index in range(140):
        arm = index % 3
        radius = 40 + 260 * math.sqrt(rng.random())
        angle = arm * 2.094 + radius / 95 + rng.uniform(-0.45, 0.45)
        systems.append({"id": index, "x": round(radius * math.cos(angle), 2), "y": round(radius * math.sin(angle), 2), "name": system_name(rng), "star": rng.choice(STAR_CLASSES)})

    lanes = set()
    for system in systems:
        nearest = sorted(systems, key=lambda other: (other["x"] - system["x"]) ** 2 + (other["y"] - system["y"]) ** 2)[1:4]
        for other in nearest[: rng.randint(2, 3)]:
            lanes.add(tuple(sorted((system["id"], other["id"]))))
    # Join any disconnected islands to their nearest reachable system.
    adjacency = {s["id"]: set() for s in systems}
    for a, b in lanes:
        adjacency[a].add(b)
        adjacency[b].add(a)
    seen, frontier = {0}, [0]
    while len(seen) < len(systems):
        while frontier:
            current = frontier.pop()
            for neighbor in adjacency[current] - seen:
                seen.add(neighbor)
                frontier.append(neighbor)
        if len(seen) == len(systems):
            break
        outside = [s for s in systems if s["id"] not in seen]
        a, b = min(((x, y) for x in outside for y in systems if y["id"] in seen), key=lambda pair: (pair[0]["x"] - pair[1]["x"]) ** 2 + (pair[0]["y"] - pair[1]["y"]) ** 2)
        lanes.add(tuple(sorted((a["id"], b["id"]))))
        adjacency[a["id"]].add(b["id"])
        adjacency[b["id"]].add(a["id"])
        seen.add(a["id"])
        frontier.append(a["id"])

    # Territory: grow each empire from a capital by breadth-first claims.
    owners: dict[int, int] = {}
    capitals = {0: 0, 1: 23, 2: 61, 3: 98, 4: 117, 5: 135, 6: 80}
    queues = {country: [capital] for country, capital in capitals.items()}
    sizes = {0: 16, 1: 13, 2: 15, 3: 11, 4: 10, 5: 9, 6: 5}
    while any(queues.values()):
        for country, queue in queues.items():
            claimed = sum(1 for owner in owners.values() if owner == country)
            if not queue or claimed >= sizes[country]:
                queue.clear()
                continue
            current = queue.pop(0)
            if current in owners:
                continue
            owners[current] = country
            queue.extend(sorted(adjacency[current] - owners.keys(), key=lambda _: rng.random()))

    known = {s for s, owner in owners.items() if owner == PLAYER}
    for _ in range(4):
        known |= {n for s in list(known) for n in adjacency[s]}
    surveyed = {s for s in known if owners.get(s) == PLAYER or rng.random() < 0.55}

    lines: list[str] = []
    out = lines.append
    out('version="Fixture v0.0.0"')
    out(f'date="{date}"')
    out("player=\n{\n\t{\n\t\tname=\"Fixture Player\"\n\t\tcountry=0\n\t}\n}")

    # Planets: one star body plus a few planets per system; colonies at owned capitals and some claims.
    planet_id = 0
    planets_by_system: dict[int, list[int]] = {}
    planet_lines = []
    colonies: dict[int, list[int]] = {c: [] for c in [*EMPIRES, *FALLEN]}
    for system in systems:
        ids = []
        for index in range(rng.randint(2, 5)):
            ids.append(planet_id)
            is_star = index == 0
            klass = "pc_g_star" if is_star else rng.choice(["pc_continental", "pc_desert", "pc_ocean", "pc_barren", "pc_gas_giant", "pc_toxic", "pc_frozen", "pc_arid"])
            owner = owners.get(system["id"])
            colony = (not is_star and owner is not None and klass in {"pc_continental", "pc_ocean", "pc_desert", "pc_arid"} and (system["id"] == capitals.get(owner) or rng.random() < 0.35))
            block = [f" {planet_id}=", " {", f'  planet_class="{klass}"', f'  name={{ key="{system["name"]} {"" if is_star else "IVX"[index % 3]}" }}', f"  coordinate={{ x={rng.uniform(-20, 20):.2f} y={rng.uniform(-20, 20):.2f} origin={system['id']} }}"]
            if system["id"] in surveyed:
                block.append("  surveyed_by=1")  # bitset: bit 0 = country 0
            if colony:
                colonies[owner].append(planet_id)
                pops = rng.randint(6, 42) if system["id"] != capitals.get(owner) else rng.randint(40, 70)
                block += [f"  owner={owner}", f"  original_owner={owner}", f"  controller={owner}", f"  num_sapient_pops={pops}", f"  stability={rng.uniform(42, 78):.1f}", "  designation=\"col_capital\"" if system["id"] == capitals.get(owner) else "  designation=\"col_mining\""]
            block.append(" }")
            planet_lines += block
            planet_id += 1
        planets_by_system[system["id"]] = ids

    # Starbases mark ownership of a system.
    starbase_lines = []
    queue_lines = []
    starbase_of: dict[int, int] = {}
    for index, (system_id, owner) in enumerate(sorted(owners.items())):
        starbase_of[system_id] = index
        level = "starbase_level_starport" if system_id == capitals[owner] else "starbase_level_outpost"
        starbase_lines += [f"  {index}=", "  {", f'   level="{level}"', f"   owner={owner}", f"   build_queue={30000 + index}", "  }"]
        queue_lines += [f"   {30000 + index}=", "   {", f"    owner={owner}", "    type=0", "    items={ }", "   }"]

    out("galactic_object=\n{")
    for system in systems:
        out(f" {system['id']}=\n {{")
        out(f"  coordinate={{ x={system['x']} y={system['y']} origin={NONE} }}")
        out(f'  name={{ key="{system["name"]}" }}')
        for planet in planets_by_system[system["id"]]:
            out(f"  planet={planet}")
        out(f'  star_class="{system["star"]}"')
        discoverers = [0] if system["id"] in known else []
        owner = owners.get(system["id"])
        if owner is not None and owner != 0:
            discoverers.append(owner)
        out("  discovery={ " + " ".join(str(c) for c in sorted(set(discoverers))) + " }")
        if system["id"] in starbase_of:
            out(f"  starbases={{ {starbase_of[system['id']]} }}")
        neighbors = sorted(adjacency[system["id"]])
        out("  hyperlane={ " + " ".join(f"{{ to={n} length={round(math.dist((system['x'], system['y']), (systems[n]['x'], systems[n]['y'])), 1)} }}" for n in neighbors) + " }")
        out(" }")
    out("}")

    # Fleets and ships.
    fleet_lines, ship_lines = [], []
    owned_fleets: dict[int, list[int]] = {c: [] for c in [*EMPIRES, *FALLEN]}
    fleet_id, ship_id = 1000, 5000
    fleet_names = {0: ["Home Guard", "First Spear", "Second Spear", "Reserve Flotilla", "Picket Squadron"]}
    for country in [*EMPIRES, *FALLEN]:
        territory = [s for s, owner in owners.items() if owner == country]
        roster = [("military", name) for name in fleet_names.get(country, [f"Fleet {n}" for n in range(1, 4)])]
        if country == PLAYER:
            roster += [("science", "Survey Vessel Aster"), ("constructor", "Construction Ship Ferrum")]
        for kind, name in roster:
            system_id = rng.choice(territory)
            ships = list(range(ship_id, ship_id + (rng.randint(4, 18) if kind == "military" else 1)))
            ship_id += len(ships)
            power = round(sum(rng.uniform(90, 260) for _ in ships), 2) if kind == "military" else 0
            klass = {"military": "shipclass_military", "science": "shipclass_science_ship", "constructor": "shipclass_constructor"}[kind]
            moving = kind == "military" and rng.random() < 0.3
            target = rng.choice(sorted(adjacency[system_id])) if moving else None
            fleet_lines += [f" {fleet_id}=", " {", f'  name={{ key="{name}" }}', f"  military_power={power}", "  ships={ " + " ".join(map(str, ships)) + " }", f"  ship_class={klass}", "  movement_manager=", "  {", f"   coordinate={{ x={rng.uniform(-30, 30):.2f} y={rng.uniform(-30, 30):.2f} origin={system_id} }}"]
            if target is not None:
                fleet_lines += [f"   target={{ coordinate={{ x=0 y=0 origin={target} }} }}", "   state=move_system"]
            else:
                fleet_lines += ["   state=move_idle"]
            fleet_lines += ["   orbit={ }", "  }", f"  settings={{ mobile=yes valid_for_combat={'yes' if kind == 'military' else 'no'} }}", f"  owner={country}", " }"]
            for ship in ships:
                ship_lines.append(f" {ship}={{ ship_design_implementation={{ design=100 upgrade={NONE} growth_stage=0 }} hitpoints={rng.randint(120, 400)} max_hitpoints=400 }}")
            owned_fleets[country].append(fleet_id)
            fleet_id += 1

    enemy = 2
    hostile_intel = []
    if war:
        for fid in owned_fleets[enemy][:2]:
            hostile_intel.append(fid)

    out("country=\n{")
    for country, name in [*EMPIRES.items(), *FALLEN.items()]:
        kind = "fallen_empire" if country in FALLEN else "default"
        out(f" {country}=\n {{")
        out(f'  name={{ key="{name}" }}')
        out(f'  type="{kind}"')
        out(f"  capital={planets_by_system[capitals[country]][1]}")
        out("  owned_planets={ " + " ".join(map(str, colonies[country])) + " }")
        out("  controlled_planets={ " + " ".join(map(str, colonies[country])) + " }")
        out(f"  military_power={sum(1.0 for _ in owned_fleets[country]) * rng.uniform(900, 3000):.2f}")
        out(f"  economy_power={rng.uniform(300, 900):.2f}")
        out(f"  tech_power={rng.uniform(200, 700):.2f}")
        out(f"  fleet_size={rng.randint(40, 160)}")
        stock = {"energy": rng.uniform(400, 4000), "minerals": rng.uniform(600, 6000), "food": rng.uniform(200, 3000), "consumer_goods": rng.uniform(100, 900), "alloys": rng.uniform(150, 1500), "influence": rng.uniform(50, 600), "unity": rng.uniform(200, 4000), "volatile_motes": rng.uniform(0, 120), "exotic_gases": rng.uniform(0, 90), "rare_crystals": rng.uniform(0, 80)}
        out("  modules=\n  {\n   standard_economy_module=\n   {\n    resources=\n    {")
        for key, value in stock.items():
            out(f"     {key}={value:.3f}")
        out("    }\n   }\n  }")
        balance = {"energy": rng.uniform(-12, 60), "minerals": rng.uniform(5, 90), "food": rng.uniform(-5, 30), "consumer_goods": rng.uniform(-4, 20), "alloys": rng.uniform(2, 40), "influence": rng.uniform(1, 5), "unity": rng.uniform(10, 80), "physics_research": rng.uniform(40, 220), "society_research": rng.uniform(40, 220), "engineering_research": rng.uniform(40, 220)}
        out("  budget=\n  {\n   current_month=\n   {\n    balance=\n    {\n     country_base=\n     {")
        for key, value in balance.items():
            out(f"      {key}={value:.3f}")
        out("     }\n    }\n   }\n  }")
        out("  tech_status=\n  {")
        for area, tech in (("physics", "tech_shields_2"), ("society", "tech_genome_mapping"), ("engineering", "tech_assembly_pattern")):
            progress = rng.uniform(80, 2400)
            # Exercise selected zero, explicitly empty and unobserved queues.
            # Consume the same RNG draws to keep unrelated fixture data stable.
            if country == PLAYER and area == "society":
                out("   society_queue=\n   {\n   }")
            elif country == PLAYER and area == "engineering":
                continue
            else:
                out(f"   {area}_queue=\n   {{\n    {{\n     progress={0 if country == PLAYER else progress:.1f}\n     technology=\"{tech}\"\n     date=\"{date}\"\n    }}\n   }}")
        if country == PLAYER:
            out("   stored_techpoints=\n   {\n    42 0 12\n   }")
        for tech in ("tech_lasers_1", "tech_fusion_power", "tech_space_exploration", "tech_corvettes"):
            out(f'   technology="{tech}"')
            out("   level=1")
        out("  }")
        if war and country in {PLAYER, enemy}:
            out("  wars=\n  {\n   0\n  }")
        out("  fleets_manager=\n  {\n   owned_fleets=\n   {")
        for fid in owned_fleets[country]:
            out(f"    {{ fleet={fid} }}")
        out("   }\n  }")
        if country == PLAYER and hostile_intel:
            out("  intel=\n  {")
            for fid in hostile_intel:
                out(f"   {{ object={fid} hostile={{ {{ owner={enemy} name={{ key=\"Korrath Raiders\" }} military_power=2400 }} }} }}")
            out("  }")
        out(" }")
    out("}")

    out("fleet_template=\n{\n}")
    out("fleet=\n{")
    lines.extend(fleet_lines)
    out("}")
    out("ships=\n{")
    lines.extend(ship_lines)
    out("}")
    out("planets=\n{\n planet=\n {")
    lines.extend(planet_lines)
    out(" }\n}")
    out("starbase_mgr=\n{\n starbases=\n {")
    lines.extend(starbase_lines)
    out(" }\n}")
    out("construction=\n{\n queue_mgr=\n {\n  queues=\n  {")
    lines.extend(queue_lines)
    out("  }\n }\n item_mgr=\n {\n  items=\n  {\n  }\n }\n}")
    for section in ("colony", "pop_jobs", "districts", "zones", "buildings", "deposit"):
        out(f"{section}=\n{{\n}}")
    if war:
        out("war=\n{\n 0=\n {\n  name=\n  {\n   key=\"Korrath Border War (fixture)\"\n  }\n  attackers=\n  {\n   {\n    country=2\n   }\n  }\n  defenders=\n  {\n   {\n    country=0\n   }\n  }\n  start_date=\"2229.11.01\"\n }\n}")
    meta = "\n".join([
        'version="Fixture v0.0.0"',
        f'name="{EMPIRES[PLAYER]}"',
        f'date="{date}"',
        "required_dlcs={ }",
        f"meta_fleets={len(owned_fleets[PLAYER])}",
        f"meta_planets={len(colonies[PLAYER])}",
        "ironman=no",
        'ogas_fixture="synthetic: generated by apps/desktop/tools/make_fixture_save.py, not a real game"',
    ])
    return meta + "\n", "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out_dir", type=Path)
    parser.add_argument("--date", default="2231.04.12")
    parser.add_argument("--war", action="store_true")
    args = parser.parse_args()
    meta, gamestate = build(args.date, args.war)
    campaign = args.out_dir / CAMPAIGN
    campaign.mkdir(parents=True, exist_ok=True)
    target = campaign / f"autosave_{args.date}.sav"
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("meta", meta)
        archive.writestr("gamestate", gamestate)
    print(target)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
