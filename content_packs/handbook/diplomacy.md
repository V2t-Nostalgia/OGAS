# Diplomacy

- Every empire has an opinion of you and a relative strength. Opinion decides what they accept; strength decides what they dare.
- Improve relations with the neighbours you want as partners; an envoy assigned to it raises opinion over time (`assign_diplomatic_leader`).
- Agreements worth having with a friendly neighbour: research agreement (both research faster), commercial pact (trade income), migration treaty (pop growth), non-aggression and defensive pacts (security). Propose with `propose_diplomatic_action`.
- A federation multiplies its members' strength once it grows. Join or found one with partners who are strong and near (`create_federation`, `join_federation`).
- A rival gives influence each month and a reason to prepare for war. Rival the neighbour you expect to fight.
- Incoming proposals wait for an answer (`respond_to_diplomatic_action`). Read them every wake-up and answer each one.
- The galactic community votes on resolutions that change rules for everyone. Vote for what helps your economy and against what targets your way of playing (`cast_galactic_vote`).
- First contact with a new empire takes an envoy and time (`track_first_contact`); finish it, because nothing else can be done with that empire until then.
- When a neighbour's fleet power passes yours or its opinion turns hostile, tell the military department and the player the numbers the same day.
