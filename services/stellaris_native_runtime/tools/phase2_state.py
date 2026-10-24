"""Compatibility module for shared platform native state queries."""
import sys
from iag.stellaris.execution import native_world as _platform
sys.modules[__name__] = _platform
