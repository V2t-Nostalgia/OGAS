# Economy

## The resources
- Energy: upkeep of almost everything, and the currency of the market. A negative energy balance drains the stockpile and then cripples the empire.
- Minerals: stations, districts, buildings; input for alloys and consumer goods.
- Food: pop upkeep and growth. A surplus beyond a small margin is better sold or turned into growth.
- Consumer goods: upkeep of specialists; input for research.
- Alloys: ships, starbases, outposts. The measure of military and expansion capacity.
- Unity: traditions and ascension perks; leader upkeep.
- Research (physics, society, engineering): technology.
- Influence: outposts, claims, edicts, some diplomacy. It grows slowly and caps low.
- Trade: collected by pops and stations; spent on market purchases and logistics.
- Strategic resources (exotic gases, rare crystals, volatile motes and others): upkeep of advanced buildings and ship components.

## Reading the balance
- Every resource has a stockpile and a monthly net. Read both. A negative net with a large stockpile is a plan; a negative net with a small stockpile is an emergency.
- Fix a deficit at its cause: build the district or station that produces the resource, staff the jobs that make it, or stop the consumer that grew too fast. Buying on the market bridges the gap while the fix is built.
- Stockpiles have caps. Anything at its cap is being thrown away every month: spend it or sell it.

## The market
- `market_buy_resource` and `market_sell_resource` trade at once; prices move against you with volume and recover over time. Buy in the amounts you need now.
- A monthly trade (`set_monthly_trade`) converts a steady surplus into a steady shortage.
- Buying minerals or alloys to finish an outpost, a colony ship or a key building a year earlier is almost always worth it.

## Growth
- More pops working good jobs is the engine. Colonies, housing and jobs in step with pop growth: see `planets`.
- Empire size (systems, colonies, pops) raises technology and tradition costs. Growing is still right: a larger empire out-produces the penalty.
- Edicts (`enable_edict`) are cheap, lasting bonuses. Keep the ones that match what the empire is doing now.
- Policies (`set_empire_policy`) and traditions shape long-term output; set them once deliberately.

## Order of spending when everything is short
1. Stop a deficit that will empty a stockpile within a year.
2. Outposts and colony ships (see `opening`).
3. Research output.
4. Alloys.
5. Everything else.
