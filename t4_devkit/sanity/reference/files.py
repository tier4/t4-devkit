"""Reading 1.0 channel files for the file reference rules."""

from __future__ import annotations

from typing import TYPE_CHECKING

import av
import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from t4_devkit.common.io import frame_label_name

from ..result import Reason

if TYPE_CHECKING:
    from pathlib import Path

    from t4_devkit.schema.v1 import SampleData, Sensor

__all__ = [
    "describe_lidar_file",
    "describe_label_file",
    "describe_label_frames",
    "label_location",
    "point_labels_path",
    "point_label_values",
    "partly_labeled_frames",
    "unowned_label_files",
    "describe_video_file",
    "lidar_column_values",
]


def describe_lidar_file(sensor: Sensor, path: Path) -> list[Reason]:
    """Return the differences between a LiDAR Parquet file and its sensor row (columns, dtypes,
    frames)."""
    declared = [(field.name, field.dtype) for field in sensor.lidar.fields]
    return _describe_parquet(sensor, pq.ParquetFile(path), declared, "")


def describe_label_file(sensor: Sensor, path: Path, point_path: Path | None) -> list[Reason]:
    """Return the differences between the point label file of a LiDAR channel and its sensor row
    (columns, dtypes, frames), and its point file when given (points per frame)."""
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
    return failures


def describe_label_frames(
    sensor: Sensor, path: Path, frames: list[SampleData], data_root: Path
) -> list[Reason]:
    """Return the per-frame label files of a LiDAR channel that are of no frame of the channel,
    or have not one label per point of their frame."""
    by_name = {frame_label_name(frame.filename): frame for frame in frames}
    record_size = np.dtype([(field.name, field.dtype) for field in sensor.lidar.fields]).itemsize
    failures = []
    for filepath in sorted(path.iterdir()):
        frame = by_name.get(filepath.name) if filepath.is_file() else None
        if frame is None:
            failures.append(Reason(f"Sensor {sensor.channel}: {filepath.name} is of no frame"))
            continue
        num_points = frame.num_points
        point_path = data_root.joinpath(frame.filename)
        if num_points is None and frame.filename.endswith(".bin") and point_path.exists():
            num_points = point_path.stat().st_size // record_size
        if num_points is not None and filepath.stat().st_size != num_points:
            failures.append(
                Reason(
                    f"Sensor {sensor.channel}: {filepath.name} has {filepath.stat().st_size} "
                    f"labels for {num_points} points"
                )
            )
    return failures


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


def label_location(sensor: Sensor) -> str:
    """Return where the point labels of a LiDAR channel are: the label file of a Parquet
    channel, the folder of label files of a channel stored per frame."""
    is_parquet = sensor.lidar.container.format.value == "parquet"
    return f"annotation/lidarseg/{sensor.channel}" + (".parquet" if is_parquet else "")


def point_labels_path(sensor: Sensor, data_root: Path) -> Path | None:
    """Return the point labels of a LiDAR channel, or None if it has none or they are not the
    file or folder `label_location` names (which `REF205` reports)."""
    if sensor.lidar is None or sensor.lidar.labels != label_location(sensor):
        return None
    path = data_root.joinpath(sensor.lidar.labels)
    if sensor.lidar.container.format.value == "parquet":
        return path if path.is_file() else None
    return path if path.is_dir() else None


def unowned_label_files(sensors: list[Sensor], data_root: Path) -> list[str]:
    """Return the files under `annotation/lidarseg/` that are the point labels of no sensor."""
    folder = data_root.joinpath("annotation/lidarseg")
    owned = {s.lidar.labels for s in sensors if s.lidar is not None and s.lidar.labels is not None}
    unowned = []
    for filepath in sorted(folder.rglob("*")) if folder.is_dir() else []:
        path = filepath.relative_to(data_root)
        if filepath.is_file() and not owned & {path.as_posix(), path.parent.as_posix()}:
            unowned.append(path.as_posix())
    return unowned


def lidar_column_values(path: Path, column: str) -> set | None:
    """Return the distinct non-null values of a column of a point or label Parquet file, or None
    if it has no such column."""
    parquet = pq.ParquetFile(path)
    if column not in parquet.schema_arrow.names:
        return None
    values = pc.unique(parquet.read(columns=[column]).column(column)).drop_null()
    return set(values.to_pylist())


def point_label_values(path: Path, column: str) -> set | None:
    """Return the distinct values of a column of the point labels of a LiDAR channel: of its
    label file, or of its per-frame label files (`label` only), or None without such a column."""
    if path.is_file():
        return lidar_column_values(path, column)
    if column != "label":
        return None
    values: set = set()
    for filepath in path.iterdir():
        if filepath.is_file():
            values |= set(np.unique(np.fromfile(filepath, dtype=np.uint8)).tolist())
    return values


def partly_labeled_frames(path: Path) -> list[int]:
    """Return the frames of a point label file that are neither labeled nor unlabeled: `label`
    or `instance` is null on some points but not all, or on all points in one column only.
    A file without the two columns has none (`REF205` reports its columns)."""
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
    """Return the differences of a Parquet file of a LiDAR channel with the columns and dtypes
    it should have and with the channel's frame count. `what` names the file in the reasons."""
    columns = [(field.name, _numpy_dtype(field.type)) for field in parquet.schema_arrow]
    failures = []
    if columns != declared:
        failures.append(
            Reason(f"Sensor {sensor.channel}: {what}columns {columns}, declared {declared}")
        )
    if parquet.num_row_groups != sensor.lidar.container.frame_count:
        failures.append(
            Reason(
                f"Sensor {sensor.channel}: {parquet.num_row_groups} {what}row groups, "
                f"'frame_count' {sensor.lidar.container.frame_count}"
            )
        )
    return failures


def _numpy_dtype(arrow_type: pa.DataType) -> str:
    """Return the NumPy name of an Arrow type, as `sensor.lidar.fields` writes it (e.g. "float32")."""
    return pa.array([], type=arrow_type).to_numpy(zero_copy_only=False).dtype.name
