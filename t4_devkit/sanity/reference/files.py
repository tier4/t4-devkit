"""Reading 1.0 channel files for the file reference rules."""

from __future__ import annotations

from typing import TYPE_CHECKING

import av
import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from t4_devkit.common.io import frame_point_labels_name

from ..result import Reason

if TYPE_CHECKING:
    from pathlib import Path

    from t4_devkit.schema.v1 import LidarSeg, SampleData, Sensor

__all__ = [
    "describe_point_file",
    "describe_radar_file",
    "describe_point_label_file",
    "describe_frame_point_labels",
    "point_labels_filename",
    "point_label_files",
    "point_label_values",
    "partly_labeled_frames",
    "unowned_point_label_files",
    "describe_video_file",
    "lidar_column_values",
]


def describe_point_file(sensor: Sensor, path: Path) -> list[Reason]:
    """Return the differences between the Parquet file of a LiDAR or radar channel and its
    sensor row (columns, dtypes, frames)."""
    declared = [(field.name, field.dtype) for field in (sensor.lidar or sensor.radar).fields]
    return _describe_parquet(sensor, pq.ParquetFile(path), declared, "")


def describe_radar_file(sensor: Sensor, path: Path) -> list[Reason]:
    """Return what the Parquet file of a radar channel lacks beyond `describe_point_file`: the
    `x`, `y`, `z` columns every radar has, and a value on every detection."""
    parquet = pq.ParquetFile(path)
    failures = []
    missing = [name for name in ("x", "y", "z") if name not in parquet.schema_arrow.names]
    if missing:
        failures.append(Reason(f"Sensor {sensor.channel}: no column {missing}"))
    with_nulls = set()
    for i in range(parquet.num_row_groups):
        scan = parquet.read_row_group(i)
        with_nulls.update(name for name in scan.column_names if scan[name].null_count)
    if with_nulls:
        failures.append(Reason(f"Sensor {sensor.channel}: nulls in columns {sorted(with_nulls)}"))
    return failures


def describe_point_label_file(
    sensor: Sensor, path: Path, point_path: Path | None, with_record: set[int]
) -> list[Reason]:
    """Return the differences between the point label file of a LiDAR channel and its sensor row
    (columns, dtypes, frames), its point file when given (points per frame) and its `lidarseg`
    records (`with_record`: the `frame_index` of the frames that have one)."""
    parquet = pq.ParquetFile(path)
    declared = [("label", "uint8"), ("instance", "int16")]  # as `docs/schema/v1/data.md`
    failures = _describe_parquet(sensor, parquet, declared, "label ")
    if point_path is not None:
        points = pq.ParquetFile(point_path).metadata
        labels = parquet.metadata
        frames = [
            i
            for i in range(min(points.num_row_groups, labels.num_row_groups))
            if points.row_group(i).num_rows != labels.row_group(i).num_rows
        ]
        if frames:
            failures.append(
                Reason(
                    f"Sensor {sensor.channel}: labels and points differ in number on frames "
                    f"{frames[:10]}"
                )
            )
    if "label" not in parquet.schema_arrow.names:
        return failures
    labeled, empty = set(), set()
    for i in range(parquet.num_row_groups):
        column = parquet.read_row_group(i, columns=["label"]).column("label")
        if len(column) == 0:  # a frame without points: labeled or not, the file is the same
            empty.add(i)
        elif column.null_count < len(column):
            labeled.add(i)
    without_labels = sorted(with_record - labeled - empty)
    if without_labels:
        failures.append(
            Reason(
                f"Sensor {sensor.channel}: frames {without_labels[:10]} have a LidarSeg record "
                "but no labels"
            )
        )
    without_record = sorted(labeled - with_record)
    if without_record:
        failures.append(
            Reason(
                f"Sensor {sensor.channel}: frames {without_record[:10]} have labels but no "
                "LidarSeg record"
            )
        )
    return failures


def describe_frame_point_labels(
    sensor: Sensor, path: Path, frame: SampleData, data_root: Path
) -> list[Reason]:
    """Return the difference between the point label file of a frame stored as its own point
    file and the frame: not one label per point."""
    num_points = frame.num_points
    point_path = data_root.joinpath(frame.filename)
    if num_points is None and frame.filename.endswith(".bin") and point_path.exists():
        fields = [(field.name, field.dtype) for field in sensor.lidar.fields]
        num_points = point_path.stat().st_size // np.dtype(fields).itemsize
    if num_points is None or path.stat().st_size == num_points:
        return []
    return [
        Reason(
            f"Sensor {sensor.channel}: {path.name} has {path.stat().st_size} labels for "
            f"{num_points} points"
        )
    ]


def describe_video_file(sensor: Sensor, path: Path) -> list[Reason]:
    """Return the differences between a camera video and its sensor row (codec, pixels, timing,
    size)."""
    camera, video = sensor.camera, sensor.camera.video
    with av.open(str(path)) as container:
        stream = container.streams.video[0]
        frame = next(container.decode(stream))
        actual = {
            "codec": stream.codec_context.codec.name,
            "pixel_format": frame.format.name,
            "bit_depth": frame.format.components[0].bits,
            "timescale": stream.time_base.denominator,
            "frame_count": stream.frames,
            "size": (frame.width, frame.height),
        }
    expected = {
        "codec": "av1",
        "pixel_format": video.pixel_format.split()[0],
        "bit_depth": video.bit_depth,
        "timescale": video.timescale,
        "frame_count": video.frame_count,
        "size": (camera.width, camera.height),
    }
    # decoders of AV1 have their own names (libdav1d, libaom-av1, ...)
    if "av1" in actual["codec"]:
        actual["codec"] = "av1"
    return [
        Reason(f"Sensor {sensor.channel}: {name} {actual[name]}, declared {expected[name]}")
        for name in expected
        if actual[name] != expected[name]
    ]


def point_labels_filename(sensor: Sensor, frame: SampleData) -> str:
    """Return where the point labels of a LiDAR frame are, the `filename` of its `lidarseg`
    record: the point label file of a Parquet channel, the frame's own label file for a channel
    stored per frame."""
    if sensor.lidar.container.format.value == "parquet":
        return f"annotation/lidarseg/{sensor.channel}.parquet"
    return f"annotation/lidarseg/{sensor.channel}/{frame_point_labels_name(frame.filename)}"


def point_label_files(records: list[LidarSeg], data_root: Path) -> list[Path]:
    """Return the point label files the `lidarseg` records name, each once, that exist. A
    file elsewhere than under `annotation/lidarseg/` is left out (`REF208` reports it)."""
    names = sorted({r.filename for r in records if r.filename.startswith("annotation/lidarseg/")})
    return [path for path in (data_root.joinpath(name) for name in names) if path.is_file()]


def unowned_point_label_files(records: list[LidarSeg], data_root: Path) -> list[str]:
    """Return the files under `annotation/lidarseg/` that no `lidarseg` record names."""
    folder = data_root.joinpath("annotation/lidarseg")
    owned = {record.filename for record in records}
    return [
        filepath.relative_to(data_root).as_posix()
        for filepath in (sorted(folder.rglob("*")) if folder.is_dir() else [])
        if filepath.is_file() and filepath.relative_to(data_root).as_posix() not in owned
    ]


def lidar_column_values(path: Path, column: str) -> set | None:
    """Return the distinct non-null values of a column of a point or label Parquet file, or None
    if it has no such column."""
    parquet = pq.ParquetFile(path)
    if column not in parquet.schema_arrow.names:
        return None
    values = pc.unique(parquet.read(columns=[column]).column(column)).drop_null()
    return set(values.to_pylist())


def point_label_values(path: Path, column: str) -> set | None:
    """Return the distinct values of a column of a point label file: of the file of a channel,
    or of the label file of one frame (`label` only), or None without such a column."""
    if path.suffix == ".parquet":
        return lidar_column_values(path, column)
    if column != "label":
        return None
    return set(np.unique(np.fromfile(path, dtype=np.uint8)).tolist())


def partly_labeled_frames(path: Path) -> list[int]:
    """Return the frames of a point label file that are neither labeled nor unlabeled: `label`
    or `instance` is null on some points but not all, or on all points in one column only.
    A file without the two columns has none (`REF208` reports its columns)."""
    parquet = pq.ParquetFile(path)
    if not {"label", "instance"} <= set(parquet.schema_arrow.names):
        return []
    frames = []
    for i in range(parquet.num_row_groups):
        table = parquet.read_row_group(i, columns=["label", "instance"])
        nulls = {table.column(name).null_count for name in ("label", "instance")}
        if nulls not in ({0}, {table.num_rows}):
            frames.append(i)
    return frames


def _describe_parquet(
    sensor: Sensor, parquet: pq.ParquetFile, declared: list[tuple[str, str]], what: str
) -> list[Reason]:
    """Return the differences of a Parquet file of a LiDAR or radar channel with the columns and
    dtypes it should have and with the channel's frame count. `what` names the file in the
    reasons."""
    columns = [(field.name, _numpy_dtype(field.type)) for field in parquet.schema_arrow]
    failures = []
    if columns != declared:
        failures.append(
            Reason(f"Sensor {sensor.channel}: {what}columns {columns}, declared {declared}")
        )
    frame_count = (sensor.lidar or sensor.radar).container.frame_count
    if parquet.num_row_groups != frame_count:
        failures.append(
            Reason(
                f"Sensor {sensor.channel}: {parquet.num_row_groups} {what}row groups, "
                f"'frame_count' {frame_count}"
            )
        )
    return failures


def _numpy_dtype(arrow_type: pa.DataType) -> str:
    """Return the NumPy name of an Arrow type, as `sensor.lidar.fields` writes it (e.g. "float32")."""
    return pa.array([], type=arrow_type).to_numpy(zero_copy_only=False).dtype.name
