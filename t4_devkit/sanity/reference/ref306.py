from __future__ import annotations

from typing import TYPE_CHECKING

from t4_devkit.schema.v1 import SchemaName

from ..checker import RecordsChecker, RuleID, RuleName, Severity
from ..registry import CHECKERS
from ..result import Reason
from .files import point_label_files, point_label_values

if TYPE_CHECKING:
    from ..context import SanityContext


__all__ = ["REF306"]


@CHECKERS.register()
class REF306(RecordsChecker):
    """A checker of REF306."""

    id = RuleID("REF306")
    name = RuleName("lidar-point-labels")
    severity = Severity.ERROR
    description = (
        "In the point label files the 'LidarSeg' records name, 'label' values are "
        "'Category.index' values, and 'instance' values are 'Instance.index' values or -1 (no "
        "object)."
    )
    tables = (
        SchemaName.LIDARSEG,
        SchemaName.CATEGORY,
        SchemaName.INSTANCE,
    )

    def check(self, context: SanityContext) -> list[Reason] | None:
        data_root = context.data_root.unwrap()
        indices = {
            "label": {c.index for c in context.load_records(SchemaName.CATEGORY).unwrap()},
            "instance": {-1}
            | {i.index for i in context.load_records(SchemaName.INSTANCE).unwrap()},
        }
        failures = []
        records = context.load_records(SchemaName.LIDARSEG).unwrap()
        for path in point_label_files(records, data_root):
            for column, known in indices.items():
                values = point_label_values(path, column)
                if values is not None and not values <= known:
                    failures.append(
                        Reason(
                            f"{path.relative_to(data_root).as_posix()}: '{column}' values "
                            f"{sorted(values - known)} not defined"
                        )
                    )
        return failures or None
