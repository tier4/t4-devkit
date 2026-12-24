from __future__ import annotations

from typing import TYPE_CHECKING

from t4_devkit.schema import SchemaName

from ..checker import RuleID, RuleName, SchemaVersion, Severity
from ..registry import CHECKERS
from ..result import Reason
from ..safety import load_json_safe
from .base import FileReferenceChecker

if TYPE_CHECKING:
    from ..context import SanityContext


__all__ = ["REF203"]


@CHECKERS.register()
class REF203(FileReferenceChecker):
    """A checker of REF203."""

    id = RuleID("REF203")
    name = RuleName("lidarseg-filename-presence")
    severity = Severity.ERROR
    versions = (SchemaVersion.V0, SchemaVersion.V1)
    description = "'LidarSeg.filename' exists."
    schema = SchemaName.LIDARSEG

    def check(self, context: SanityContext) -> list[Reason] | None:
        filepath = context.to_schema_file(self.schema).unwrap()
        records = load_json_safe(filepath).unwrap()
        data_root = context.data_root.unwrap()
        # each file once: in 1.0 the records of a channel name the same file
        filenames = dict.fromkeys(record["filename"] for record in records)
        return [
            Reason(f"File not found: {filename}")
            for filename in filenames
            if not data_root.joinpath(filename).exists()
        ] or None
