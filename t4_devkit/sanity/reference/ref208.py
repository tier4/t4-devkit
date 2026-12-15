from __future__ import annotations

from collections import defaultdict
from typing import TYPE_CHECKING

from t4_devkit.schema.v1 import SchemaName

from ..checker import RecordsChecker, RuleID, RuleName, Severity
from ..registry import CHECKERS
from ..result import Reason
from .files import (
    describe_frame_point_labels,
    describe_point_label_file,
    point_labels_filename,
    unowned_point_label_files,
)

if TYPE_CHECKING:
    from ..context import SanityContext


__all__ = ["REF208"]


@CHECKERS.register()
class REF208(RecordsChecker):
    """A checker of REF208."""

    id = RuleID("REF208")
    name = RuleName("point-label-file-description")
    severity = Severity.ERROR
    description = (
        "Each 'LidarSeg' is of a LiDAR frame, the only one of that frame, and its 'filename' is "
        "the point label file of the frame's channel under 'annotation/lidarseg/'. The file has "
        "the columns 'label' and 'instance', one row group per frame of the channel and one row "
        "per point; the frames with a 'LidarSeg' have labels and the others none. No other file "
        "is under 'annotation/lidarseg/'."
    )
    tables = (
        SchemaName.SENSOR,
        SchemaName.SAMPLE_DATA,
        SchemaName.LIDARSEG,
    )

    def check(self, context: SanityContext) -> list[Reason] | None:
        data_root = context.data_root.unwrap()
        sensors = {s.token: s for s in context.load_records(SchemaName.SENSOR).unwrap()}
        frames = {f.token: f for f in context.load_records(SchemaName.SAMPLE_DATA).unwrap()}
        records = context.load_records(SchemaName.LIDARSEG).unwrap()
        failures = [
            Reason(f"{path} is the point labels of no LidarSeg")
            for path in unowned_point_label_files(records, data_root)
        ]
        # per Parquet channel (sensor token), the `frame_index` of its frames with a record
        with_record: dict[str, set[int]] = defaultdict(set)
        seen = set()
        for record in records:
            frame = frames.get(record.sample_data_token)
            if frame is None:  # reported by REF012
                continue
            sensor = sensors.get(frame.sensor_token)
            if sensor is None or sensor.lidar is None:
                failures.append(Reason(f"LidarSeg {record.token}: not of a LiDAR frame"))
                continue
            if frame.token in seen:
                failures.append(
                    Reason(f"LidarSeg {record.token}: SampleData {frame.token} has another one")
                )
                continue
            seen.add(frame.token)
            expected = point_labels_filename(sensor, frame)
            if record.filename != expected:
                failures.append(
                    Reason(
                        f"LidarSeg {record.token}: 'filename' is {record.filename!r}, "
                        f"not {expected!r}"
                    )
                )
            elif data_root.joinpath(record.filename).is_dir():
                failures.append(Reason(f"LidarSeg {record.token}: 'filename' is a folder"))
            elif sensor.lidar.container.format.value != "parquet":
                path = data_root.joinpath(record.filename)
                if path.is_file():  # a missing file is reported by REF203
                    failures += describe_frame_point_labels(sensor, path, frame, data_root)
            elif frame.frame_index is not None:
                with_record[sensor.token].add(frame.frame_index)

        for token, indices in with_record.items():
            sensor = sensors[token]
            path = data_root.joinpath(f"annotation/lidarseg/{sensor.channel}.parquet")
            if not path.is_file():  # reported by REF203
                continue
            container = sensor.lidar.container
            point_path = data_root.joinpath(container.path) if container.path else None
            if point_path is not None and not point_path.exists():
                point_path = None
            failures += describe_point_label_file(sensor, path, point_path, indices)
        return failures or None
