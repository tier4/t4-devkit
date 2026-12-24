from __future__ import annotations

import tempfile
from pathlib import Path

import numpy as np
import pyarrow.parquet as pq
import pypcd4
import pytest
from PIL import Image

from t4_devkit.common.io import (
    frame_point_labels_name,
    load_image,
    load_json,
    load_point_labels,
    load_pointcloud,
    save_json,
    save_point_labels,
    save_pointcloud,
    save_video,
)

SAMPLE_PARQUET = Path(__file__).parents[1] / "sample/t4dataset_v1/data/LIDAR_TOP/LIDAR_TOP.parquet"


def test_json_io() -> None:
    """Test read/write json data."""
    data = {"foo": 1, "bar": [1, 2, 3, 4]}

    with tempfile.NamedTemporaryFile(suffix=".json", delete=False) as f:
        save_json(data, f.name)

        ret = load_json(f.name)

        assert ret == data


def test_load_pointcloud_parquet() -> None:
    """All fields come back in the dtype stored in the file; `columns` selects fields."""
    frame = load_pointcloud(SAMPLE_PARQUET, frame_index=1)
    assert list(frame) == ["x", "y", "z", "intensity", "ring"]
    assert frame["ring"].dtype == np.uint16
    assert len(frame["x"]) == 8

    assert list(load_pointcloud(SAMPLE_PARQUET, frame_index=0, columns=["x", "z"])) == ["x", "z"]

    with pytest.raises(ValueError, match="frame_index"):
        load_pointcloud(SAMPLE_PARQUET)


def test_load_pointcloud_bin(tmp_path: Path) -> None:
    """A .bin file is read with the layout given in `fields`."""
    fields = [("x", "float32"), ("y", "float32"), ("z", "float32"), ("ring", "uint16")]
    data = np.array([(1, 2, 3, 7), (4, 5, 6, 8)], dtype=fields)
    data.tofile(tmp_path / "frame.bin")

    frame = load_pointcloud(tmp_path / "frame.bin", fields=fields)
    assert frame["ring"].tolist() == [7, 8]
    assert frame["z"].dtype == np.float32

    with pytest.raises(ValueError, match="fields"):
        load_pointcloud(tmp_path / "frame.bin")


def test_load_pointcloud_packed_bin(tmp_path: Path) -> None:
    """A `.pcd.bin` frame that is only in its channel's t4pack reads like the file."""
    from t4_devkit.common.t4pack import delete_loose_frames, pack_directory

    fields = [(name, "float32") for name in ("x", "y", "z", "intensity", "channel")]
    channel = tmp_path / "data" / "LIDAR_CONCAT"
    channel.mkdir(parents=True)
    expected = np.arange(20, dtype=np.float32).reshape(-1, 5)
    expected.tofile(channel / "00000.pcd.bin")
    pack_directory(channel)
    delete_loose_frames(channel)

    frame = load_pointcloud(channel / "00000.pcd.bin", fields=fields)
    assert list(frame) == [name for name, _ in fields]
    assert np.array_equal(np.stack(list(frame.values()), axis=1), expected)
    assert np.array_equal(
        load_pointcloud(channel / "00000.pcd.bin", fields=fields, columns=["z"])["z"],
        expected[:, 2],
    )

    with pytest.raises(FileNotFoundError):
        load_pointcloud(channel / "00001.pcd.bin", fields=fields)
    with pytest.raises(ValueError, match="float32 columns"):
        load_pointcloud(channel / "00000.pcd.bin", fields=fields[:4])


def test_load_pointcloud_pcd(tmp_path: Path) -> None:
    """A .pcd file is read with the layout in its header."""
    points = np.arange(10, dtype=np.float32).reshape(2, 5)
    pypcd4.PointCloud.from_xyzir_points(points).save(tmp_path / "frame.pcd")

    frame = load_pointcloud(tmp_path / "frame.pcd")
    assert list(frame) == ["x", "y", "z", "intensity", "ring"]
    assert frame["ring"].dtype == np.uint16


def test_load_image_file(tmp_path: Path) -> None:
    path = tmp_path / "frame.png"
    pixels = np.random.default_rng(0).integers(0, 256, (4, 6, 3), dtype=np.uint8)
    Image.fromarray(pixels).save(path)

    assert np.array_equal(load_image(path), pixels)


def test_save_pointcloud(tmp_path: Path) -> None:
    """Frames come back bit-exact in their dtypes, one row group each, empty frames included."""
    fields = [
        ("x", "float32"),
        ("intensity", "uint8"),
        ("channel", "uint16"),
        ("time_stamp", "uint32"),
    ]
    rng = np.random.default_rng(0)
    frames = [
        {
            "x": rng.normal(size=n).astype(np.float32),
            "intensity": rng.integers(0, 256, n).astype(np.uint8),
            "channel": rng.integers(0, 128, n).astype(np.uint16),
            "time_stamp": rng.integers(0, 100_000_000, n).astype(np.uint32),
        }
        for n in (5, 0, 3)
    ]
    path = tmp_path / "LIDAR_TOP.parquet"

    assert save_pointcloud(path, frames, fields) == 3
    for frame_index, expected in enumerate(frames):
        frame = load_pointcloud(path, frame_index=frame_index)
        assert list(frame) == [name for name, _ in fields]
        for name, dtype in fields:
            assert frame[name].dtype == np.dtype(dtype)
            assert np.array_equal(frame[name], expected[name])

    columns = pq.ParquetFile(path).metadata.row_group(0).to_dict()["columns"]
    encodings = {column["path_in_schema"]: column["encodings"] for column in columns}
    assert "BYTE_STREAM_SPLIT" in encodings["x"]
    assert "RLE_DICTIONARY" in encodings["intensity"]
    assert "DELTA_BINARY_PACKED" in encodings["channel"]
    assert "DELTA_BINARY_PACKED" in encodings["time_stamp"]


@pytest.mark.parametrize(
    ("dtype", "bit_depth", "max_value"), [(np.uint8, 8, 255), (np.uint16, 10, 65535)]
)
def test_save_video(tmp_path: Path, dtype, bit_depth: int, max_value: int) -> None:
    """Frames read back by index, in any order, close to what was written."""
    images = []
    for i in range(3):
        image = np.zeros((48, 64, 3), dtype=dtype)
        image[..., 0] = np.linspace(0, max_value, 64).astype(dtype)
        image[..., 1] = max_value // 4 * i
        images.append(image)
    path = tmp_path / "CAM_FRONT.mp4"

    video = save_video(path, iter(images), frame_rate=10)
    assert video["frame_count"] == 3 and video["timescale"] == 10
    assert video["bit_depth"] == bit_depth
    for frame_index in (2, 0, 1):
        image = load_image(path, frame_index=frame_index)
        assert image.dtype == dtype and image.shape == (48, 64, 3)
        # lossy, but the green level of each frame is kept
        green = image[..., 1].mean() / max_value
        assert abs(green - 0.25 * frame_index) < 0.03

    with pytest.raises(IndexError):
        load_image(path, frame_index=3)


def test_save_pointcloud_null_column(tmp_path: Path) -> None:
    """A field that is None in a frame is written null and left out when read."""
    fields = [("x", "float32"), ("label", "uint8")]
    frames = [
        {"x": np.array([1.0, 2.0], dtype=np.float32), "label": np.array([0, 3], dtype=np.uint8)},
        {"x": np.array([4.0], dtype=np.float32), "label": None},
    ]
    path = tmp_path / "LIDAR_TOP.parquet"

    assert save_pointcloud(path, frames, fields) == 2
    assert load_pointcloud(path, frame_index=0)["label"].tolist() == [0, 3]
    assert list(load_pointcloud(path, frame_index=1)) == ["x"]

    # what the reader returns can be written back as it is
    again = tmp_path / "again.parquet"
    save_pointcloud(again, [load_pointcloud(path, frame_index=i) for i in range(2)], fields)
    assert list(load_pointcloud(again, frame_index=1)) == ["x"]


def test_point_labels(tmp_path: Path) -> None:
    """A label file has one row group per frame: a frame's labels (`instance` -1 when not
    given), or as many null rows as the frame has points; per-frame files hold `label` only."""
    path = tmp_path / "LIDAR_TOP.parquet"
    label = np.array([0, 3, 3], dtype=np.uint8)
    instance = np.array([-1, 0, 1], dtype=np.int16)
    frames = [{"label": label, "instance": instance}, np.int64(5), {"label": label}]
    assert save_point_labels(path, frames) == 3
    with pytest.raises(ValueError, match="needs 'label'"):
        save_point_labels(tmp_path / "no_label.parquet", [{"instance": instance}])

    parquet = pq.ParquetFile(path)
    assert [parquet.metadata.row_group(i).num_rows for i in range(3)] == [3, 5, 3]
    assert [(f.name, str(f.type)) for f in parquet.schema_arrow] == [
        ("label", "uint8"),
        ("instance", "int16"),
    ]
    labels = load_point_labels(path, frame_index=0)
    assert np.array_equal(labels["label"], label) and np.array_equal(labels["instance"], instance)
    assert load_point_labels(path, frame_index=1) is None
    assert load_point_labels(path, frame_index=2)["instance"].tolist() == [-1] * 3

    # the label file of one frame, of a channel stored per frame
    assert frame_point_labels_name("data/LIDAR_TOP/00012.pcd.bin") == "00012.bin"
    label.tofile(tmp_path / "00012.bin")
    labels = load_point_labels(tmp_path / "00012.bin")
    assert np.array_equal(labels["label"], label) and labels["instance"].tolist() == [-1] * 3
