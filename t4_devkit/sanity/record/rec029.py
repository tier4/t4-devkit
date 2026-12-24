from __future__ import annotations

from typing import TYPE_CHECKING

from t4_devkit.schema.v1 import SchemaName

from ..checker import RecordsChecker, RuleID, RuleName, Severity
from ..reference.files import partly_labeled_frames, point_label_files
from ..registry import CHECKERS
from ..result import Reason

if TYPE_CHECKING:
    from ..context import SanityContext


__all__ = ["REC029"]


@CHECKERS.register()
class REC029(RecordsChecker):
    """A checker of REC029."""

    id = RuleID("REC029")
    name = RuleName("point-labels-reserved")
    severity = Severity.ERROR
    description = (
        "When the dataset has point labels ('LidarSeg' records): the 'Category' with 'index' 0 "
        "is named 'unpainted', and in a channel's point label file each frame's 'label' and "
        "'instance' are both null on all points or both set on all points."
    )
    tables = (
        SchemaName.LIDARSEG,
        SchemaName.CATEGORY,
    )

    def check(self, context: SanityContext) -> list[Reason] | None:
        records = context.load_records(SchemaName.LIDARSEG).unwrap()
        failures = []
        if records:
            names = [
                c.name for c in context.load_records(SchemaName.CATEGORY).unwrap() if c.index == 0
            ]
            if not names:
                failures.append(Reason("No 'Category' with 'index' 0 ('unpainted')"))
            elif names != ["unpainted"]:
                failures.append(Reason(f"'Category' with 'index' 0 is {names}, not 'unpainted'"))

        data_root = context.data_root.unwrap()
        for path in point_label_files(records, data_root):
            if path.suffix != ".parquet":  # the label file of one frame labels every point
                continue
            frames = partly_labeled_frames(path)
            if frames:
                failures.append(
                    Reason(
                        f"{path.relative_to(data_root).as_posix()}: 'label' and 'instance' are "
                        f"not both null or both set on all points of frames {frames[:10]}"
                    )
                )
        return failures or None
