from __future__ import annotations

import hashlib
import json
import os
import threading
from fractions import Fraction
from functools import lru_cache
from typing import Any, Iterable, Mapping, Sequence

import av
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pypcd4
from PIL import Image
from typing_extensions import TYPE_CHECKING

from .t4pack import PackReader, find_pack

if TYPE_CHECKING:
    from t4_devkit.typing import PathLike

__all__ = (
    "load_json",
    "save_json",
    "load_pointcloud",
    "save_pointcloud",
    "load_point_labels",
    "save_point_labels",
    "frame_point_labels_name",
    "load_image",
    "save_video",
    "file_sha256",
    "V0_BIN_FIELDS",
)

# 0.x `.bin` layout: this list cut to `num_pts_feats`, all float32 (as written by the converter).
# `.bin` stores no names; these are the 1.0 names (0.x calls `channel` "ring").
V0_BIN_FIELDS = ("x", "y", "z", "intensity", "channel", "return_type", "time_stamp")


def load_json(filename: PathLike) -> Any:
    """Load json data from specified filepath.

    Args:
        filename (PathLike): File path to .json file.

    Returns:
        Loaded data.
    """
    with open(filename, "r") as f:
        data = json.load(f)
    return data


def save_json(data: Any, filename: PathLike) -> None:
    """Save data into json file.

    Args:
        data (Any): Data to be saved.
        filename (PathLike): File path to save as json.
    """
    with open(filename, "w") as f:
        json.dump(data, f, ensure_ascii=False, indent=4)


def file_sha256(filepath: PathLike) -> str:
    """Return the SHA-256 of a file, read in 1 MiB chunks (videos and rosbags can be large).

    Args:
        filepath (PathLike): File to hash.

    Returns:
        The hex digest.
    """
    digest = hashlib.sha256()
    with open(os.fspath(filepath), "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_pointcloud(
    filepath: PathLike,
    *,
    frame_index: int | None = None,
    fields: Sequence[tuple[str, str]] | None = None,
    columns: Sequence[str] | None = None,
    keep_null: bool = False,
) -> dict[str, np.ndarray]:
    """Load one pointcloud frame as one array per point field, in the dtype stored in the file.

    The layout is read from the file itself (`.parquet`, `.pcd`), or from `fields` for `.bin`,
    which has no header. Compression and encodings are read from the file.

    A 0.x `.pcd.bin` frame that is not a file is read from the t4pack of its channel when there
    is one (`data/<CHANNEL>.pack`), with the same values.

    Args:
        filepath (PathLike): `.parquet` file of a channel, or `.pcd` / `.bin` file of one frame.
        frame_index (int | None, optional): Frame to read from a `.parquet` file (one row group per frame).
        fields (Sequence[tuple[str, str]] | None, optional): (name, dtype) of each point field
            of a `.bin` file, in order, e.g. from `sensor.lidar.fields`.
        columns (Sequence[str] | None, optional): Fields to return; all fields if None.
        keep_null (bool, optional): Whether to return a `.parquet` column that is null on every
            point of the frame. It is left out by default.

    Returns:
        Arrays of shape (N,) keyed by field name, in file order. A null in a `.parquet` column
        comes back as NaN, in a float array.
    """
    filepath = os.fspath(filepath)
    if filepath.endswith(".parquet"):
        if frame_index is None:
            raise ValueError("frame_index is required for a .parquet file")
        mtime = os.stat(filepath).st_mtime_ns
        frame = _open_parquet(filepath, mtime, os.getpid()).read_row_group(
            frame_index, columns=columns
        )
        # a column null on every point (e.g. the labels of a frame without labels) is left out
        return {
            name: frame[name].to_numpy()
            for name in frame.column_names
            if keep_null or frame.num_rows == 0 or frame[name].null_count < frame.num_rows
        }

    if filepath.endswith(".pcd"):
        data = pypcd4.PointCloud.from_path(filepath).pc_data
    elif filepath.endswith(".bin"):
        if fields is None:
            raise ValueError("fields is required for a .bin file")
        dtype = np.dtype(list(fields))
        if not os.path.exists(filepath) and (pack := find_pack(filepath)) is not None:
            data = _load_packed_frame(pack, os.path.basename(filepath), dtype)
        else:
            data = np.fromfile(filepath, dtype=dtype)
    else:
        raise ValueError(f"Unexpected filetype: {filepath}")

    names = data.dtype.names if columns is None else columns
    return {name: data[name] for name in names}


def save_pointcloud(
    filepath: PathLike,
    frames: Iterable[Mapping[str, np.ndarray]],
    fields: Sequence[tuple[str, str]],
    *,
    compression: str = "zstd",
    compression_level: int | None = 1,
) -> int:
    """Save the frames of a LiDAR channel as one Parquet file, one row group per frame.

    Columns are `fields`, in order. Encodings are chosen by dtype, the smallest in the 1.0
    benchmark that every tested reader (pyarrow, Polars, DuckDB) reads: floats BYTE_STREAM_SPLIT,
    8-bit integers dictionary, wider integers (e.g. timestamps) DELTA_BINARY_PACKED. Readers do
    not depend on them.

    Args:
        filepath (PathLike): `.parquet` file to write.
        frames (Iterable[Mapping[str, np.ndarray]]): Arrays of shape (N,) keyed by field name,
            one mapping per frame. A frame may have no points. A field that is missing or None
            is null on every point of the frame.
        fields (Sequence[tuple[str, str]]): (name, dtype) of each column, e.g. from
            `sensor.lidar.fields`.
        compression (str, optional): Parquet compression codec.
        compression_level (int | None, optional): Codec level; None for codecs without levels
            (e.g. "snappy", "none").

    Returns:
        The number of frames written.
    """
    return _save_row_groups(filepath, frames, fields, compression, compression_level)


def save_point_labels(
    filepath: PathLike,
    frames: Iterable[Mapping[str, np.ndarray] | int],
    *,
    compression: str = "zstd",
    compression_level: int | None = 1,
) -> int:
    """Save the point-wise labels of a LiDAR channel as one Parquet file, one row group per
    frame, matched by position with the channel's point file: the same frames in the same
    order, each with one row per point in point order.

    Args:
        filepath (PathLike): `.parquet` file to write.
        frames (Iterable[Mapping[str, np.ndarray] | int]): Per frame, the arrays `label`
            (`category.index` of each point) and `instance` (`instance.index`, or -1 without
            object; all -1 if left out), or the number of points of a frame without labels,
            which is written null on every point.
        compression (str, optional): Parquet compression codec.
        compression_level (int | None, optional): Codec level; None for codecs without levels.

    Returns:
        The number of frames written.

    Raises:
        ValueError: If a frame given as arrays has no `label`.
    """
    fields = (("label", "uint8"), ("instance", "int16"))
    return _save_row_groups(
        filepath,
        (_with_instance(frame) for frame in frames),
        fields,
        compression,
        compression_level,
    )


def _with_instance(frame: Mapping[str, np.ndarray] | int) -> Mapping[str, np.ndarray] | int:
    """Return a frame of labels with `instance` -1 on every point when it has none.

    Raises:
        ValueError: If a frame given as arrays has no `label`.
    """
    if isinstance(frame, (int, np.integer)):
        return int(frame)
    if frame.get("label") is None:
        raise ValueError("A labeled frame needs 'label'; give the number of points otherwise")
    if frame.get("instance") is not None:
        return frame
    return {"label": frame["label"], "instance": np.full(len(frame["label"]), -1, np.int16)}


def frame_point_labels_name(filename: str) -> str:
    """Return the name of the point label file of a frame stored as its own point file: the
    point file's name up to its first dot, with `.bin` (`data/LIDAR_TOP/00012.pcd.bin` has
    `00012.bin`).

    Args:
        filename (str): `sample_data.filename` of the frame.

    Returns:
        The file name, inside the folder `annotation/lidarseg/<CHANNEL>`.
    """
    return os.path.basename(filename).split(".")[0] + ".bin"


def load_point_labels(
    filepath: PathLike, *, frame_index: int | None = None
) -> dict[str, np.ndarray] | None:
    """Load the point-wise labels of one LiDAR frame, one value per point in point order.

    Args:
        filepath (PathLike): `lidarseg.filename` under the dataset root: the point label file
            of the frame's channel (`.parquet`), or the frame's own label file (`.bin`).
        frame_index (int | None, optional): `sample_data.frame_index` of the frame, to read
            from a channel's point label file.

    Returns:
        The arrays `label` (uint8) and `instance` (int16; all -1 for a frame's own label file,
        which has none), or None if the frame has no labels in a channel's file. A frame
        without points gives empty arrays in a channel's file, labeled or not.
    """
    filepath = os.fspath(filepath)
    if filepath.endswith(".parquet"):
        return load_pointcloud(filepath, frame_index=frame_index) or None
    label = np.fromfile(filepath, dtype=np.uint8)
    return {"label": label, "instance": np.full(len(label), -1, dtype=np.int16)}


def _save_row_groups(
    filepath: PathLike,
    frames: Iterable[Mapping[str, np.ndarray] | int],
    fields: Sequence[tuple[str, str]],
    compression: str,
    compression_level: int | None,
) -> int:
    """Write one row group per frame and return their number. A frame given as a number is
    that many rows, null in every column."""
    schema = pa.schema([(name, pa.from_numpy_dtype(np.dtype(dtype))) for name, dtype in fields])
    encodings = {}
    for field in schema:
        if pa.types.is_floating(field.type):
            encodings[field.name] = "BYTE_STREAM_SPLIT"
        elif field.type.bit_width > 8:
            encodings[field.name] = "DELTA_BINARY_PACKED"
    num_frames = 0
    with pq.ParquetWriter(
        os.fspath(filepath),
        schema,
        compression=compression,
        compression_level=compression_level,
        use_dictionary=[field.name for field in schema if field.name not in encodings],
        column_encoding=encodings,
    ) as writer:
        for frame in frames:
            if isinstance(frame, int):
                values, num_points = [None] * len(fields), frame
            else:
                values = [frame.get(name) for name, _ in fields]
                num_points = next((len(v) for v in values if v is not None), None)
            if num_points is None:
                raise ValueError(f"Frame {num_frames} has no field with values")
            columns = [
                pa.nulls(num_points, field.type)
                if value is None
                else pa.array(np.asarray(value, dtype=dtype), field.type)
                for field, (_, dtype), value in zip(schema, fields, values)
            ]
            # one row group per frame, also for a frame without points
            writer.write_table(pa.table(columns, schema=schema), row_group_size=max(num_points, 1))
            num_frames += 1
    return num_frames


def _load_packed_frame(pack: str, name: str, dtype: np.dtype) -> np.ndarray:
    """Return a frame of a t4pack file as records of `dtype`.

    A pack stores float32 columns, the 0.x `.bin` layout, so `dtype` must be that many float32
    fields.
    """
    mtime = os.stat(pack).st_mtime_ns
    reader = _open_pack(pack, mtime, os.getpid(), threading.get_ident())
    if name not in reader:
        raise FileNotFoundError(f"{name} is neither a file nor a frame of {pack}")
    points = reader.read_frame_by_name(name)
    if any(dtype[i] != np.float32 for i in range(len(dtype))) or points.shape[1] != len(dtype):
        raise ValueError(
            f"{pack}: {name} has {points.shape[1]} float32 columns, the fields given are {dtype}"
        )
    return np.ascontiguousarray(points, dtype=np.float32).view(dtype).reshape(-1)


@lru_cache(maxsize=32)
def _open_pack(filepath: str, mtime: int, pid: int, thread: int) -> PackReader:
    """Open a t4pack file once per process, thread and file version.

    Opening reads the frame index, and a reader is not shared between threads. `mtime`, `pid`
    and `thread` are only part of the cache key.
    """
    return PackReader(filepath)


@lru_cache(maxsize=32)
def _open_parquet(filepath: str, mtime: int, pid: int) -> pq.ParquetFile:
    """Open a Parquet file once per process and file version, memory-mapped.

    Reopening per frame re-reads the footer. `mtime` and `pid` are only part of the cache key,
    so a rewritten file or a forked worker gets its own handle.
    """
    return pq.ParquetFile(filepath, memory_map=True)


def load_image(filepath: PathLike, *, frame_index: int | None = None) -> np.ndarray:
    """Load one camera frame as an RGB image.

    With `frame_index`, the file is a video (one per channel) read with PyAV: container, codec,
    pixel format, bit depth, color range and matrix, and timing all come from the file.
    Without it, the file is one image per frame (`.jpg`, `.png`, ...) read with Pillow.

    Args:
        filepath (PathLike): Video file of a channel, or image file of one frame.
        frame_index (int | None, optional): Frame to read from a video file.

    Returns:
        Image of shape (H, W, 3); uint8, or uint16 for video stored with more than 8 bits.
    """
    filepath = os.fspath(filepath)
    if frame_index is None:
        with Image.open(filepath) as image:
            return np.asarray(image.convert("RGB"))

    mtime = os.stat(filepath).st_mtime_ns
    container = _open_video(filepath, mtime, os.getpid(), threading.get_ident())
    stream = container.streams.video[0]
    # Constant frame rate: frame i is shown at i / rate seconds after the first frame.
    pts = (stream.start_time or 0) + round(frame_index / (stream.average_rate * stream.time_base))
    # Seeks to the nearest keyframe at or before `pts` (the frame itself for intra-only video).
    container.seek(pts, stream=stream)
    for frame in container.decode(stream):
        if frame.pts == pts:
            # Decoded frames are YUV (e.g. yuv420p); convert to RGB at the stored bit depth so
            # 8 bits per channel -> "rgb24" (uint8), more (e.g. 10-bit yuv420p10le) ->
            # "rgb48le" (uint16). `components[0]` is the luma plane.
            bit_depth = frame.format.components[0].bits
            rgb_format = "rgb48le" if bit_depth > 8 else "rgb24"
            return frame.reformat(
                format=rgb_format,
                src_colorspace=frame.colorspace,
                src_color_range=frame.color_range,
            ).to_ndarray()
        if frame.pts > pts:
            break
    raise IndexError(f"Frame {frame_index} not found in {filepath}")


def save_video(
    filepath: PathLike,
    frames: Iterable[np.ndarray],
    frame_rate: int,
    *,
    preset: int = 6,
    crf: int = 26,
) -> dict[str, Any]:
    """Save the frames of a camera channel as one AV1 MP4 video, with PyAV's SVT-AV1.

    Every frame is a keyframe. The track timescale is the frame rate, so a frame's pts is its
    `frame_index`. Colors are YUV 4:2:0, full range, BT.601.

    Args:
        filepath (PathLike): `.mp4` file to write.
        frames (Iterable[np.ndarray]): RGB images of shape (H, W, 3), all the same size: uint8 for
            8-bit video, uint16 for 10-bit video.
        frame_rate (int): Frames per second.
        preset (int, optional): SVT-AV1 preset (speed vs size).
        crf (int, optional): SVT-AV1 quality (lower is better).

    Returns:
        The values of `sensor.camera.video`, except `path`.
    """
    os.environ.setdefault("SVT_LOG", "1")
    container = av.open(
        os.fspath(filepath),
        mode="w",
        options={"movflags": "+faststart", "video_track_timescale": str(frame_rate)},
    )
    stream = None
    num_frames = 0
    bit_depth, pixel_format = 8, "yuv420p"
    with container:
        for image in frames:
            if stream is None:
                # uint16 frames: 10-bit video
                if image.dtype == np.uint16:
                    bit_depth, pixel_format = 10, "yuv420p10le"
                stream = _add_video_stream(container, image, frame_rate, pixel_format, preset, crf)
            rgb = av.VideoFrame.from_ndarray(image, format="rgb48le" if bit_depth > 8 else "rgb24")
            frame = rgb.reformat(
                format=pixel_format,
                dst_colorspace=av.video.reformatter.Colorspace.ITU601,
                dst_color_range=av.video.reformatter.ColorRange.JPEG,
            )
            frame.pts = num_frames
            container.mux(stream.encode(frame))
            num_frames += 1
        if stream is not None:
            container.mux(stream.encode())
    return {
        "format": "av1_mp4",
        "codec_profile": f"svt-av1 preset{preset} crf{crf} intra",
        "pixel_format": f"{pixel_format} full-range bt601",
        "bit_depth": bit_depth,
        "frame_count": num_frames,
        "timescale": frame_rate,
    }


def _add_video_stream(
    container: av.container.OutputContainer,
    image: np.ndarray,
    frame_rate: int,
    pixel_format: str,
    preset: int,
    crf: int,
) -> av.video.stream.VideoStream:
    """Return the AV1 stream of a camera video, sized by its first image."""
    stream = container.add_stream("libsvtav1", rate=frame_rate)
    stream.height, stream.width = image.shape[:2]
    stream.pix_fmt = pixel_format
    stream.time_base = Fraction(1, frame_rate)
    context = stream.codec_context
    context.gop_size = 1  # every frame a keyframe
    context.options = {
        "preset": str(preset),
        "crf": str(crf),
        # all intra, no scene detection or film grain, quiet
        "svtav1-params": "pred-struct=0:scd=0:film-grain=0:fast-decode=2:lp=0:log-level=1",
    }
    # full range, BT.601 matrix, BT.709 primaries, sRGB transfer (FFmpeg enum values)
    context.color_range = 2
    context.colorspace = 5
    context.color_primaries = 1
    context.color_trc = 13
    return stream


@lru_cache(maxsize=32)
def _open_video(filepath: str, mtime: int, pid: int, thread: int) -> av.container.InputContainer:
    """Open a video file once per process, thread and file version.

    A container keeps decoding state, so threads do not share one. `mtime`, `pid` and `thread`
    are only part of the cache key.
    """
    container = av.open(filepath)
    # One decoding thread: random access decodes one frame after each seek, where FFmpeg's
    # default threading only adds latency (2880x1860 AV1: ~30 ms/frame default, ~20 ms with 1).
    container.streams.video[0].codec_context.thread_count = 1
    return container
