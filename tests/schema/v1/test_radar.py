from __future__ import annotations

import json
import shutil
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from t4_devkit.common.io import load_pointcloud
from t4_devkit.dataclass import RadarPointCloud
from t4_devkit.sanity import sanity_check
from t4_devkit.schema.v1 import (
    DatasetWriter,
    NewVersion,
    SampleData,
    SchemaName,
    Sensor,
    load_dataset,
)
from t4_devkit.viewer.color import pointcloud_color
from tests.helpers import SAMPLE_V1

# The detection fields of a Continental ARS548, as `docs/schema/v1/data.md` lists them.
ARS548_FIELDS = [
    ("x", "float32"),
    ("y", "float32"),
    ("z", "float32"),
    ("azimuth", "float32"),
    ("azimuth_std", "float32"),
    ("elevation", "float32"),
    ("elevation_std", "float32"),
    ("range", "float32"),
    ("range_std", "float32"),
    ("range_rate", "float32"),
    ("range_rate_std", "float32"),
    ("rcs", "int8"),
    ("measurement_id", "uint16"),
    ("positive_predictive_value", "uint8"),
    ("classification", "uint8"),
    ("multi_target_probability", "uint8"),
    ("object_id", "uint16"),
    ("ambiguity_flag", "uint8"),
]
CHANNEL = "RADAR_FRONT_CENTER"
RADAR_FILE = f"data/{CHANNEL}/{CHANNEL}.parquet"


def _scan(num_detections: int) -> dict[str, np.ndarray]:
    """One scan with a different value in every field."""
    return {
        name: np.arange(num_detections, dtype=dtype) + position
        for position, (name, dtype) in enumerate(ARS548_FIELDS)
    }


def _radar_block(frame_count: int) -> dict:
    return {
        "container": {
            "format": "parquet",
            "path": RADAR_FILE,
            "frame_count": frame_count,
            "compression": "zstd",
        },
        "fields": [{"name": name, "dtype": dtype} for name, dtype in ARS548_FIELDS],
        "frame_id": "front_center/radar_link",
    }


def _sensor(radar: dict | None) -> dict:
    return {
        "channel": CHANNEL,
        "index": 2,
        "modality": "radar",
        "translation": [3.5, 0.0, 0.5],
        "rotation": [1.0, 0.0, 0.0, 0.0],
        "camera": None,
        "lidar": None,
        "radar": radar,
        "hardware": {
            "make": "Continental",
            "model": "ARS548",
            "serial_number": None,
            "firmware_version": None,
        },
    }


def _with_radar(tmp_path: Path, num_points: tuple[int, int] = (4, 6)) -> Path:
    """Return version 1 of the 1.0 sample with a radar channel of two scans, one on each of the
    first two LiDAR frames' samples."""
    source_root = tmp_path / "sample" / "0"
    shutil.copytree(SAMPLE_V1, source_root)
    new = NewVersion(source_root, tmp_path / "sample" / "1", changes="test: radar channel")
    path, frame_count = new.writer.write_radar(CHANNEL, [_scan(4), _scan(6)], ARS548_FIELDS)
    sensor = Sensor.new(_sensor(_radar_block(frame_count)))
    new.tables[SchemaName.SENSOR].append(sensor)
    lidar_frames = [
        f for f in new.tables[SchemaName.SAMPLE_DATA] if f.token in ("lidar0", "lidar1")
    ]
    scans = []
    for index, lidar in enumerate(sorted(lidar_frames, key=lambda f: f.timestamp)):
        scans.append(
            SampleData.new(
                {
                    "sample_token": lidar.sample_token,
                    "ego_pose_token": lidar.ego_pose_token,
                    "sensor_token": sensor.token,
                    "filename": path,
                    "frame_index": index,
                    "fileformat": "parquet",
                    "num_points": num_points[index],
                    "timestamp": lidar.timestamp,
                    "is_key_frame": False,
                    "is_valid": True,
                    "next": None,
                    "prev": None,
                }
            )
        )
    scans[0].next, scans[1].prev = scans[1].token, scans[0].token
    new.tables[SchemaName.SAMPLE_DATA] += scans
    new.save()
    return tmp_path / "sample"


def _failed(dataset: Path) -> dict[str, list[str]]:
    reports = sanity_check(dataset.as_posix(), revision="1").reports
    return {r.id: [str(reason) for reason in r.reasons] for r in reports if r.is_failed()}


def test_radar_channel(tmp_path: Path) -> None:
    """A radar channel is written as one Parquet file, read back per scan with the dtypes of its
    fields, listed in the manifest, and passes the 1.0 rules."""
    dataset = _with_radar(tmp_path)
    root = dataset / "1"

    assert _failed(dataset) == {}
    loaded = load_dataset(root)
    assert loaded.manifest.capabilities.modalities.radar == [CHANNEL]
    assert RADAR_FILE in [asset.path for asset in loaded.manifest.assets]
    sensor = next(s for s in loaded.tables[SchemaName.SENSOR] if s.channel == CHANNEL)
    assert sensor.radar.frame_id == "front_center/radar_link"
    assert [(f.name, f.dtype) for f in sensor.radar.fields] == ARS548_FIELDS

    scan = load_pointcloud(root / RADAR_FILE, frame_index=1)
    assert [(name, values.dtype.name) for name, values in scan.items()] == ARS548_FIELDS
    assert scan["rcs"].tolist() == [11, 12, 13, 14, 15, 16]
    cloud = RadarPointCloud.from_file((root / RADAR_FILE).as_posix(), frame_index=0)
    assert cloud.points.shape == (18, 4)


def test_radar_block_is_one_parquet_file() -> None:
    """A radar sensor needs its radar block, stored as one Parquet file."""
    with pytest.raises(ValueError, match="only the 'radar' block must be set"):
        Sensor.new(_sensor(None))
    for change in ({"format": "pcd"}, {"path": None}):
        block = _radar_block(2)
        block["container"].update(change)
        with pytest.raises(ValueError, match="one Parquet file"):
            Sensor.new(_sensor(block))


def test_radar_scan_without_detections(tmp_path: Path) -> None:
    """A scan without detections is an empty row group: written, counted and read as such."""
    writer = DatasetWriter(tmp_path / "dataset")
    path, frame_count = writer.write_radar(CHANNEL, [_scan(0), _scan(3)], ARS548_FIELDS)
    assert frame_count == 2
    file = (tmp_path / "dataset" / path).as_posix()
    assert RadarPointCloud.from_file(file, frame_index=0).points.shape == (18, 0)
    assert RadarPointCloud.from_file(file, frame_index=1).points.shape == (18, 3)
    assert pointcloud_color(RadarPointCloud.from_file(file, frame_index=0)).shape == (0, 4)
    with pytest.raises(FileExistsError):
        writer.write_radar(CHANNEL, [_scan(1)], ARS548_FIELDS)


def test_radar_model_with_other_fields(tmp_path: Path) -> None:
    """A radar model declares its own fields: the file is read whatever their number. It needs
    x, y, z and a value on every detection (REF205); a null is read as NaN, not dropped."""
    dataset = _with_radar(tmp_path)
    root = dataset / "1"
    fields = [("x", "float32"), ("y", "float32"), ("z", "float32"), ("velocity", "float32")]
    sensor_path = root / "annotation" / "sensor.json"
    sensors = json.loads(sensor_path.read_text())
    sensors[-1]["radar"]["fields"] = [{"name": name, "dtype": dtype} for name, dtype in fields]
    sensor_path.write_text(json.dumps(sensors))

    schema = pa.schema([(name, pa.from_numpy_dtype(dtype)) for name, dtype in fields])
    scans = [{name: [1.0] * count for name, _ in fields} for count in (4, 6)]
    with pq.ParquetWriter(root / RADAR_FILE, schema) as writer:
        for scan in scans:
            writer.write_table(pa.table(scan, schema=schema))
    assert "REF205" not in _failed(dataset)
    cloud = RadarPointCloud.from_file((root / RADAR_FILE).as_posix(), frame_index=1)
    assert cloud.points.shape == (4, 6)
    assert cloud.fields == ["x", "y", "z", "velocity"]

    scans[0]["velocity"] = [None] * 4
    with pq.ParquetWriter(root / RADAR_FILE, schema) as writer:
        for scan in scans:
            writer.write_table(pa.table(scan, schema=schema))
    assert _failed(dataset)["REF205"] == [f"Sensor {CHANNEL}: nulls in columns ['velocity']"]
    cloud = RadarPointCloud.from_file((root / RADAR_FILE).as_posix(), frame_index=0)
    assert cloud.points.shape == (4, 4) and np.isnan(cloud.points[3]).all()


def test_write_radar_refuses_incomplete_scans(tmp_path: Path) -> None:
    shutil.copytree(SAMPLE_V1, tmp_path / "sample" / "0")
    new = NewVersion(tmp_path / "sample" / "0", tmp_path / "sample" / "1", changes="test")
    with pytest.raises(ValueError, match=r"needs the fields \['z'\]"):
        new.writer.write_radar(CHANNEL, [], [("x", "float32"), ("y", "float32")])
    scan = _scan(2)
    scan["rcs"] = None
    with pytest.raises(ValueError, match=r"scan 0 has no values for \['rcs'\]"):
        new.writer.write_radar(CHANNEL, [scan], ARS548_FIELDS)


def test_radar_file_rules(tmp_path: Path) -> None:
    """The file rules cover a radar channel: its columns (REF205), the number of detections of a
    scan (REF206) and the file its frames name (REF204)."""
    dataset = _with_radar(tmp_path, num_points=(4, 5))
    assert list(_failed(dataset)) == ["REF206"]

    sensor_path = dataset / "1" / "annotation" / "sensor.json"
    sensors = json.loads(sensor_path.read_text())
    sensors[-1]["radar"]["fields"][11]["dtype"] = "float32"  # `rcs` is stored as int8
    sensor_path.write_text(json.dumps(sensors))
    failed = _failed(dataset)
    assert "REF205" in failed and "rcs" in failed["REF205"][0]

    sensors[-1]["radar"]["fields"][11]["dtype"] = "int8"
    sensors[-1]["radar"]["container"]["frame_count"] = 3  # the channel has two scans
    sensor_path.write_text(json.dumps(sensors))
    assert "REC019" in _failed(dataset)

    frames_path = dataset / "1" / "annotation" / "sample_data.json"
    frames = json.loads(frames_path.read_text())
    frames[-1]["filename"] = "data/other.parquet"
    frames_path.write_text(json.dumps(frames))
    assert "REF204" in _failed(dataset)
