# Planets

## How a planet works
- Pops live on the planet and work jobs. Jobs come from districts and buildings. A job nobody works produces nothing; a pop without a job produces nothing. Keep the two in step.
- Districts are the bulk of a planet's jobs: city districts (housing and specialist capacity), industrial (alloys and consumer goods), generator (energy), mining (minerals), agriculture (food). How many of each a planet can hold depends on its size and deposits.
- Zones specialise a planet's city districts (research, industry, unity, trade, fortress and others) and unlock the building slots that go with them. `build_zone` sets one.
- Buildings add or improve jobs and give planet-wide bonuses. `build_building` needs a free slot in a matching zone.
- Housing below zero and amenities below zero lower stability; low stability lowers output and can turn into unrest. Crime does the same slowly.
- Blockers occupy district capacity until cleared (`clear_blocker`).

## What to build
- Read the planet first: free jobs, unemployed pops, free housing, amenities, stability, what is already queued.
- Unemployed pops or free jobs near zero: build jobs, of the kind the empire is short of.
- Many free jobs already: build nothing that only adds jobs. Build housing if it is negative, or wait for pops.
- Negative housing: a city district.
- Give each planet a role and build to it: a mining world mines, a research world researches. `set_colony_designation` matches the role and adds a bonus to it.
- The capital carries research and industry early; new colonies start with what the empire lacks most.
- One item in the queue per planet at a time is enough; an empty queue on a planet with unemployed pops is a mistake.

## Colonies in their first years
- A fresh colony has few pops. One district that gives them jobs, then follow its growth.
- Resettling pops (`resettle_population`) moves workers to where jobs are when a planet is over capacity.

## Costs
- Districts and buildings cost minerals and have monthly upkeep. Advanced buildings cost strategic resources too. Check the price the game quotes before queuing; when minerals are short, buy them rather than leaving a needed build unqueued for a year.
