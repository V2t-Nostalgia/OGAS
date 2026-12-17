# The first decades: explore, claim, settle

The empire that owns more systems and more colonies by 2230 wins the rest of the game. Everything in the opening serves expansion.

## What a good opening looks like
- Year 0: all three research slots busy; the science ship surveying; a second science ship ordered at the home starbase; the construction ship building mining and research stations in the home system.
- Years 1-5: three science ships out. Every surveyed system next to your border gets an outpost as soon as you can pay for it. The first colony ship is on its way to the best habitable world found.
- By 2210: about 8-12 systems, 2-3 colonies, a second construction ship.
- By 2230: 20 or more systems, 5 or more colonies, the home sector's chokepoints held by upgraded starbases.
If the empire is behind these numbers, expansion is the first order of every wake-up until it has caught up.

## Science ships
- A science ship without a survey order is the most expensive idle thing you own early on. `survey_system` it to the nearest unsurveyed system; when nearby systems are done, send it further.
- Each science ship needs a scientist aboard (`hire_scientist`, `assign_scientist`).
- Two to four science ships are worth their cost in the first twenty years. Build more with `build_ship`.
- Surveying finds anomalies (`research_anomaly`), archaeology sites (`excavate_archaeological_site`) and special projects (`start_special_project`). Do them: they pay research, resources and unique bonuses.

## Outposts
- `build_outpost` needs a construction ship, a surveyed system that nobody owns, alloys and influence. The cost rises with distance from your border, so claim neighbours first and grow outward one jump at a time.
- Priority: systems with habitable worlds, then chokepoints (a system whose hyperlanes are the only way into your space), then systems rich in minerals, energy or research deposits.
- Influence is for outposts in the opening. Sitting at the influence cap means systems you did not claim.
- After an outpost stands, the same construction ship builds `build_mining_station` and `build_research_station` on the system's deposits.

## Colonies
- Every habitable world inside your borders that your species can live on gets a colony. `build_colony_ship` at a shipyard, then `colonize_with_existing_ship` at the target. A colony ship that exists is sent the same day.
- Low habitability still pays: the colony grows pops and unlocks its districts. Settle it anyway unless the empire cannot afford the upkeep right now.
- A new colony needs nothing for a while, then housing and jobs as pops arrive. See `planets`.

## Paying for it
- Minerals build stations, districts and buildings; alloys build ships and outposts; energy pays upkeep and buys on the market.
- A stockpile near its cap is waste. Buy what is short with what is long (`market_buy_resource`, `market_sell_resource`), or set a monthly trade.
- Unity buys traditions (`activate_tradition`). Expansion and Discovery first: cheaper outposts, faster colonies, better surveys.
