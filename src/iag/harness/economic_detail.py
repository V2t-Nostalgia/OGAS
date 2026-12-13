"""Pinned, responsibility-scoped economic reads through the existing tool registry."""
from __future__ import annotations

import hashlib
import json
from copy import deepcopy

from iag.harness.contracts import ToolDefinition
from iag.harness.economic_observation import mapping, number

DETAIL_NAME = "economy_governance__inspect_economic_observation"

# Definitions belong to source metrics, not to individual fixtures or model goals.
DEFINITIONS = {
    "stability": ("Colony stability", "stability_points", "metrics.stability", 1),
    "crime": ("Colony crime", "crime_points", "metrics.crime", 1),
    "free_housing": ("Available housing capacity", "saved_housing_units", "metrics.free_housing_raw", 1),
    "free_amenities": ("Available amenity capacity", "saved_amenity_units", "metrics.free_amenities_raw", 1),
    "unemployed_pops": ("Legacy estimate from the saved employable counter minus recorded employed pops; unknown when the counter is absent", "pops", "metrics.unemployed_raw", 1),
    "population_raw": ("Recorded sapient population count in current game units", "pops", "metrics.sapient_pops_raw", 1),
    "total_population_raw": ("Saved colony total population, including non-sapient pops", "pops", "metrics.num_pops_raw", 1),
    "population_by_category": ("Population group sizes summed by saved category; civilian populations are distinct from unemployment", "pops_by_category", "metrics.population_by_category", 1),
    "potential_ideology_followers_raw": ("Saved pops eligible to follow an ideology", "pops", "metrics.potential_ideology_followers_raw", 1),
    "employable_population_raw": ("Recorded employable population count", "pops", "metrics.employable_pops_raw", 1),
    "employed_population_raw": ("Sum of recorded population assigned to jobs", "pops", "metrics.employed_raw", 1),
    "free_jobs": ("Unfilled workforce capacity: max workforce minus assigned workforce, floored at zero", "workforce_units", "metrics.free_workforce_raw", 1),
    "resource_profit": ("Colony resource profit by resource", "resource_units_per_saved_month", "metrics.resource_profit", 1),
    "resource_production": ("Colony production by resource", "resource_units_per_saved_month", "metrics.resource_production", 1),
    "resource_upkeep": ("Colony upkeep by resource", "resource_units_per_saved_month", "metrics.resource_upkeep", 1),
    "construction": ("Recorded queue items, progress and resource metadata", "structured_queue", "construction", 1),
    "active_jobs": ("Job records: employed_raw counts pops; workforce_raw and max_workforce_raw measure workforce", "structured_population_and_workforce", "metrics.active_jobs", 1),
    "zones": ("Recorded zone identities and installed buildings", "structured_zone_records", "zones", 1),
    "districts": ("Recorded district types, levels and zone relations", "structured_district_records", "districts", 1),
}


def definitions(keys):
    return {key: {"definition": DEFINITIONS[key][0], "unit": DEFINITIONS[key][1],
                  "source": DEFINITIONS[key][2], "time_basis": "snapshot game_date",
                  "scope": "colony"} for key in keys}


def read_metric(planet, key):
    _, _, path, divisor = DEFINITIONS[key]
    value = planet
    for part in path.split('.'):
        value = mapping(value).get(part)
    if key in {"construction", "active_jobs", "zones", "districts"}:
        valid = isinstance(value, dict if key == "construction" else list)
    elif key.startswith('resource_') or key == 'population_by_category':
        valid = isinstance(value, dict)
        if valid:
            value = {k: v if number(v) else None for k, v in value.items()}
    else:
        valid = number(value)
        if valid:
            value /= divisor
    return {"value": deepcopy(value) if valid else None,
            "quality": "derived" if valid and divisor != 1 else "observed" if valid else "unknown"}


class EconomicDetailProvider:
    """Decorate an authorized provider for one immutable observation, never live memory."""

    def __init__(self, registry, observation):
        self.registry = registry
        self.observation = observation.model_copy(deep=True)
        self.raw = deepcopy(mapping(observation.state.get('domains')).get('economy'))
        self.sha256 = hashlib.sha256(json.dumps(self.raw, sort_keys=True).encode()).hexdigest()

    def _authorized(self, session_id, country_id):
        obs = self.observation
        return (session_id == obs.session_id and country_id == obs.country_id
                and bool(obs.snapshot_id) and isinstance(self.raw, dict)
                and any(t.application_id == 'economy_governance' and t.domain == 'economy'
                        for t in self.registry.catalog(session_id, country_id)))

    def catalog(self, *, session_id, country_id):
        existing = list(self.registry.catalog(session_id, country_id))
        if self._authorized(session_id, country_id):
            existing.append(ToolDefinition(
                name=DETAIL_NAME, domain='economy', application_id='economy_governance', read_only=True,
                tags=['observation_detail'],
                description='Read selected economic fields for a planet in the frozen observation pinned by the backend. Choose planet_id and fields from the summary. Returns original evidence and units; no live refresh, writes or Native legality claims.',
                parameters={'type':'object','additionalProperties':False,
                            'properties':{'snapshot_id':{'type':'string','enum':[self.observation.snapshot_id]},
                                          'planet_id':{'type':'integer'},
                                          'fields':{'type':'array','items':{'type':'string','enum':list(DEFINITIONS)},
                                                    'minItems':1,'maxItems':8,'uniqueItems':True}},
                            'required':['planet_id','fields']}))
        return existing

    def invoke(self, *, session_id, country_id, name, arguments):
        if name != DETAIL_NAME:
            return self.registry.provider.invoke(session_id=session_id, country_id=country_id,
                                                 name=name, arguments=arguments)
        if not self._authorized(session_id, country_id):
            raise ValueError('Economic observation is outside Application authority')
        if set(arguments) - {'snapshot_id'} != {'planet_id','fields'}:
            raise ValueError('Required arguments: planet_id, fields')
        if arguments.get('snapshot_id', self.observation.snapshot_id) != self.observation.snapshot_id:
            raise ValueError('Snapshot mismatch; use this observation snapshot_id')
        keys = arguments['fields']
        if (not isinstance(keys,list) or not 1 <= len(keys) <= 8
                or any(not isinstance(k,str) or k not in DEFINITIONS for k in keys)
                or len(set(keys)) != len(keys) or type(arguments['planet_id']) is not int):
            raise ValueError('Select 1-8 unique documented fields and an integer planet_id')
        matches = [(i,p) for i,p in enumerate(self.raw.get('planets',[]))
                   if isinstance(p,dict) and p.get('planet_id') == arguments['planet_id']]
        if len(matches) != 1:
            raise ValueError('Planet not uniquely present in this owned observation')
        index, planet = matches[0]
        if planet.get('owner_id') is not None and str(planet['owner_id']) != country_id:
            raise ValueError('Planet is outside the owned country scope')
        values = {key: {**read_metric(planet,key),
                        'source_path':f'/domains/economy/planets/{index}/'+DEFINITIONS[key][2].replace('.','/')}
                  for key in keys}
        return {'schema':'economic_detail.v1','evidence_kind':'frozen_observation',
                'snapshot_id':self.observation.snapshot_id,'game_date':self.observation.game_date,
                'country_id':country_id,'planet_id':arguments['planet_id'],
                'source_sha256':self.sha256,'definitions':definitions(keys),'metrics':values,
                'source_errors':deepcopy(self.observation.errors),
                'construction_semantics':'Queue resources are recorded metadata; payment status and remaining cost require separate evidence.',
                'native_validation':'Not performed; execution requires fresh Native validation.'}
