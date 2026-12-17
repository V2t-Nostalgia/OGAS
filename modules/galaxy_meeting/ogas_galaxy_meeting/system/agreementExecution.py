"""Structured political terms. These describe intent, never grant authority."""
from __future__ import annotations

import hashlib
import json
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, StrictInt, model_validator

Country = Annotated[StrictInt, Field(ge=0, lt=0xFFFFFFFF)]
Resource = Literal['energy', 'minerals', 'alloys', 'consumer_goods', 'food', 'rare_crystals']
RESOURCE_KINDS = {'energy': 1, 'minerals': 2, 'alloys': 3, 'consumer_goods': 4, 'food': 5, 'rare_crystals': 6}


class PairTerms(BaseModel):
    model_config = ConfigDict(extra='forbid', frozen=True)
    actor_country_id: Country
    target_country_id: Country

    @model_validator(mode='after')
    def distinct(self):
        if self.actor_country_id == self.target_country_id:
            raise ValueError('agreement execution requires two distinct countries')
        return self

    def digest(self):
        return hashlib.sha256(json.dumps(self.model_dump(mode='json'), sort_keys=True,
                                        separators=(',', ':')).encode()).hexdigest()


class CompensationTerms(PairTerms):
    kind: Literal['compensation']
    resource: Resource
    amount: Annotated[StrictInt, Field(ge=1, le=100000)]


class CeasefireTerms(PairTerms):
    kind: Literal['ceasefire']


class GrantDisputeTerms(PairTerms):
    kind: Literal['grant_dispute_cb']
    duration_days: Literal[360] = 360


class DeclareDisputeTerms(PairTerms):
    kind: Literal['declare_dispute_war']
    war_goal_id: Literal['wg_ogas_enforce_demands'] = 'wg_ogas_enforce_demands'


class VanillaProposalTerms(PairTerms):
    kind: Literal['vanilla_proposal']
    # The existing Native diplomacy port, not this library, owns its supported
    # proposal list and all target/engine validation. This is a semantic key.
    proposal: str = Field(min_length=1, max_length=80, pattern=r'^[a-z][a-z0-9_]+$')


ExecutionTerms = Annotated[CompensationTerms | CeasefireTerms | GrantDisputeTerms |
                           DeclareDisputeTerms | VanillaProposalTerms, Field(discriminator='kind')]


class ConfirmedAgreementEffect(BaseModel):
    """Internal platform acknowledgement; never a model-callable action."""
    model_config = ConfigDict(extra='forbid', frozen=True)
    commitment_id: UUID
    session_id: str = Field(min_length=1)
    request_id: str = Field(min_length=1, max_length=128)
    execution: ExecutionTerms
    status: Literal['confirmed_by_save', 'confirmed_by_live_read']
    verified: Literal[True]
    effect_observed: Literal[True]
    observation_sha256: str = Field(pattern=r'^[0-9a-f]{64}$',
        validation_alias=AliasChoices('observation_sha256', 'save_sha256'))
