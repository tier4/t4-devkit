from __future__ import annotations

from typing import TYPE_CHECKING

from t4_devkit.schema.v1 import SchemaName

from ..checker import RecordsChecker, RuleID, RuleName, Severity
from ..reference.files import partly_labeled_frames, point_labels_path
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
        "When a LiDAR channel has point labels ('lidar.labels'): the 'Category' with 'index' 0 "
        "is named 'unpainted', and each frame's 'label' and 'instance' are both null on all points "
        "or both set on all points."
    )
    tables = (
        SchemaName.SENSOR,
        SchemaName.CATEGORY,
    )

    def check(self, context: SanityContext) -> list[Reason] | None:
        sensors = [
            sensor
            for sensor in context.load_records(SchemaName.SENSOR).unwrap()
            if sensor.lidar is not None and sensor.lidar.labels is not None
        ]
        failures = []
        if sensors:
            names = [
                c.name for c in context.load_records(SchemaName.CATEGORY).unwrap() if c.index == 0
            ]
            if not names:
                failures.append(Reason("No 'Category' with 'index' 0 ('unpainted')"))
            elif names != ["unpainted"]:
                failures.append(Reason(f"'Category' with 'index' 0 is {names}, not 'unpainted'"))

        data_root = context.data_root.unwrap()
        for sensor in sensors:
            path = point_labels_path(sensor, data_root)
            if path is None or not path.is_file():  # per-frame files label every point
                continue
            frames = partly_labeled_frames(path)
            if frames:
                failures.append(
                    Reason(
                        f"Sensor {sensor.channel}: 'label' and 'instance' are not both null or "
                        f"both set on all points of frames {frames[:10]}"
                    )
                )
        return failures or None
