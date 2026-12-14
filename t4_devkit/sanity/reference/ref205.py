from __future__ import annotations

from typing import TYPE_CHECKING

from t4_devkit.schema.v1 import SchemaName

from ..checker import RecordsChecker, RuleID, RuleName, Severity
from ..registry import CHECKERS
from ..result import Reason
from .files import (
    describe_label_file,
    describe_label_frames,
    describe_lidar_file,
    describe_video_file,
    label_location,
    unowned_label_files,
)

if TYPE_CHECKING:
    from t4_devkit.schema.v1 import Sensor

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
        "Point labels ('lidar.labels') are the channel's file or folder under "
        "'annotation/lidarseg/', exist, have one label per point of each frame, and no other "
        "file is under 'annotation/lidarseg/'."
    )
    tables = (
        SchemaName.SENSOR,
        SchemaName.SAMPLE_DATA,
    )

    def check(self, context: SanityContext) -> list[Reason] | None:
        data_root = context.data_root.unwrap()
        sensors = context.load_records(SchemaName.SENSOR).unwrap()
        failures = [
            Reason(f"{path} is the point labels of no sensor")
            for path in unowned_label_files(sensors, data_root)
        ]
        for sensor in sensors:
            if sensor.camera is not None and sensor.camera.video is not None:
                path = data_root.joinpath(sensor.camera.video.path)
                if path.exists():
                    failures += describe_video_file(sensor, path)
            elif sensor.lidar is not None:
                failures += self._check_lidar(context, sensor)
        return failures or None

    def _check_lidar(self, context: SanityContext, sensor: Sensor) -> list[Reason]:
        data_root = context.data_root.unwrap()
        lidar = sensor.lidar
        failures = []
        point_path = None
        if lidar.container.path is not None and lidar.container.format.value == "parquet":
            path = data_root.joinpath(lidar.container.path)
            if path.exists():
                point_path = path
                failures += describe_lidar_file(sensor, path)
        if lidar.labels is None:
            return failures

        if lidar.labels != label_location(sensor):
            return failures + [
                Reason(
                    f"Sensor {sensor.channel}: 'labels' is {lidar.labels!r}, "
                    f"not {label_location(sensor)!r}"
                )
            ]
        labels = data_root.joinpath(lidar.labels)
        if not labels.exists():
            failures.append(Reason(f"Sensor {sensor.channel}: {lidar.labels} not found"))
        elif lidar.container.format.value == "parquet":
            if labels.is_file():
                failures += describe_label_file(sensor, labels, point_path)
            else:
                failures.append(Reason(f"Sensor {sensor.channel}: {lidar.labels} is not a file"))
        elif labels.is_dir():
            frames = [
                frame
                for frame in context.load_records(SchemaName.SAMPLE_DATA).unwrap()
                if frame.sensor_token == sensor.token
            ]
            failures += describe_label_frames(sensor, labels, frames, data_root)
        else:
            failures.append(Reason(f"Sensor {sensor.channel}: {lidar.labels} is not a folder"))
        return failures
