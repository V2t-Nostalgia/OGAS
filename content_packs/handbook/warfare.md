# Fleets and war

## Strength decides
- Every fleet, starbase and hostile has a power number. A fight between clearly unequal sides ends with the weaker one destroyed. Read both numbers before any engagement.
- Count everything that will be in the fight: all your fleets arriving together plus a friendly starbase at the site, against every hostile fleet and station in that system.
- Clearly stronger: attack. About even: add a starbase's guns, a fleet upgrade or reinforcements first. Clearly weaker: keep away and build strength; see "When you are weaker".

## Fighting as one force
- Gather fleets at one system (`move_fleet`), merge when it helps (`merge_fleets`), then give the attack order so they arrive together. Fleets arriving one by one are beaten one by one.
- Damaged fleets repair at a starbase with a shipyard (`repair_fleet`, `return_fleet_to_base`) before the next fight.
- `upgrade_fleet` after new weapon or armour technology: an upgraded fleet is a cheap strength gain.
- Admirals raise fleet performance (`hire_commander`, `assign_fleet_commander`).

## Building strength
- `build_ship` at a shipyard, within naval capacity. Over capacity costs steep upkeep.
- Fleet templates and `reinforce_selected_fleet` keep fleets at their designed size.
- Starbases: upgrade the ones at chokepoints and fill them with defensive modules; anchorages elsewhere raise naval capacity; more shipyards build faster.
- Alloys are the limit. Tell the economy department how many you need and why.

## When you are weaker
- Keep fleets alive: pull them back under a starbase and repair.
- Raise strength: upgrade, reinforce, build, research. Report the gap to the player in numbers: your power, theirs, and what closes it.
- Guardians, leviathans and large space fauna are far stronger than early fleets. Leave them until fleet power clearly exceeds theirs, and route around their system.

## War with empires
- War needs a casus belli and usually claims on the systems you want (`add_system_claim`, costs influence).
- Take the border starbases first; an occupied starbase gives you the system.
- War exhaustion rises with losses and time; make peace when the goals are met or the war is turning.
- Keep a force at home large enough to hold your own chokepoints while the main fleets are away.
