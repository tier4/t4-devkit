from __future__ import annotations

from t4_devkit.schema.v1 import SchemaName

from ..checker import RuleID, RuleName, Severity
from ..registry import CHECKERS
from .base import TableFieldChecker

__all__ = ["FMT041"]


@CHECKERS.register()
class FMT041(TableFieldChecker):
    """A checker of FMT041."""

    id = RuleID("FMT041")
    name = RuleName("lidarseg-field")
    severity = Severity.ERROR
    description = "All 'LidarSeg' records are valid."
    table = SchemaName.LIDARSEG
