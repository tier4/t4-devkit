from __future__ import annotations

from t4_devkit.schema import SchemaName

from ..checker import RuleID, RuleName, SchemaVersion, Severity
from ..registry import CHECKERS
from .base import RecordReferenceChecker

__all__ = ["REF012"]


@CHECKERS.register()
class REF012(RecordReferenceChecker):
    """A checker of REF012."""

    id = RuleID("REF012")
    name = RuleName("lidarseg-to-sample-data")
    severity = Severity.ERROR
    versions = (SchemaVersion.V0, SchemaVersion.V1)
    description = "'LidarSeg.sample_data_token' refers to 'SampleData' record."
    source = SchemaName.LIDARSEG
    target = SchemaName.SAMPLE_DATA
    reference = "sample_data_token"
