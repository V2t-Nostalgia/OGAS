"""Compatibility module for shared platform native operations."""
import sys
from iag.stellaris.execution import native_operations as _platform
sys.modules[__name__] = _platform
