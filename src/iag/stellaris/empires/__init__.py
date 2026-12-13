"""Configured Stellaris empires, Phase 1: models, serializer, pre-validation, resolver."""

from .fingerprint import (
    CountryProfile,
    Drift,
    design_fingerprint,
    design_fingerprint_sha256,
)
from .models import (
    ConfiguredCampaignSpec,
    ConfiguredEmpireSpec,
    EmpireFlagSpec,
    FlagTextureSpec,
    GalaxySetupSpec,
    RulerDesignSpec,
    SpeciesDesignSpec,
    load_campaign_spec,
)
from .resolver import (
    BINDINGS_SCHEMA_VERSION,
    EmpireBinding,
    EmpireResolution,
    EmpireResolutionError,
    ResolutionFailure,
    SaveIdentity,
    resolve_campaign,
)
from .serializer import (
    USER_EMPIRE_DESIGNS_FILENAME,
    serialize_empire_design,
    serialize_headless_settings,
    serialize_user_empire_designs,
)
from .validator import Issue, PrevalidationError, PrevalidationReport, validate_campaign

__all__ = [
    "BINDINGS_SCHEMA_VERSION",
    "USER_EMPIRE_DESIGNS_FILENAME",
    "ConfiguredCampaignSpec",
    "ConfiguredEmpireSpec",
    "CountryProfile",
    "Drift",
    "EmpireBinding",
    "EmpireFlagSpec",
    "EmpireResolution",
    "EmpireResolutionError",
    "FlagTextureSpec",
    "GalaxySetupSpec",
    "Issue",
    "PrevalidationError",
    "PrevalidationReport",
    "ResolutionFailure",
    "RulerDesignSpec",
    "SaveIdentity",
    "SpeciesDesignSpec",
    "design_fingerprint",
    "design_fingerprint_sha256",
    "load_campaign_spec",
    "resolve_campaign",
    "serialize_empire_design",
    "serialize_headless_settings",
    "serialize_user_empire_designs",
    "validate_campaign",
]
