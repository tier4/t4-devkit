from __future__ import annotations

from typing import TYPE_CHECKING

from t4_devkit.schema.v1 import SchemaName

from ..checker import RecordsChecker, RuleID, RuleName, Severity
from ..registry import CHECKERS
from ..result import Reason
from .files import describe_point_file, describe_radar_file, describe_video_file

if TYPE_CHECKING:
    from ..context import SanityContext


__all__ = ["REF205"]


@CHECKERS.register()
class REF205(RecordsChecker):
    """A checker of REF205."""

    id = RuleID("REF205")
    name = RuleName("sensor-file-description")
    severity = Severity.ERROR
    description = (
        "Each channel file matches its 'sensor' row: Parquet columns, dtypes and one row group per "
        "frame; video codec, pixel format, bit depth, timescale, frame count and frame size. "
        "A radar file has x, y, z and no nulls."
    )
    tables = (SchemaName.SENSOR,)

    def check(self, context: SanityContext) -> list[Reason] | None:
        data_root = context.data_root.unwrap()
        failures = []
        for sensor in context.load_records(SchemaName.SENSOR).unwrap():
            if sensor.camera is not None and sensor.camera.video is not None:
                path = data_root.joinpath(sensor.camera.video.path)
                if path.exists():
                    failures += describe_video_file(sensor, path)
            elif (points := sensor.lidar or sensor.radar) and points.container.path is not None:
                path = data_root.joinpath(points.container.path)
                if path.exists() and points.container.format.value == "parquet":
                    failures += describe_point_file(sensor, path)
                    if sensor.radar is not None:
                        failures += describe_radar_file(sensor, path)
        return failures or None
