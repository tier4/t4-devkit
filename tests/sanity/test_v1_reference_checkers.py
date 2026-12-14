from __future__ import annotations

import shutil
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from tests.helpers import SampleCopy

set_field = SampleCopy.set_field


def _lidar(records: list[dict], **fields) -> list[dict]:
    """Edit the `lidar` block of the LiDAR sensor."""
    records[1]["lidar"].update(fields)
    return records


MISSING = "0" * 32

# (rule, table, change): each change breaks what the rule checks.
CASES = [
    ("REF012", "lidarseg", lambda r: set_field(r, 0, sample_data_token=MISSING)),
    ("REF015", "sample_data", lambda r: set_field(r, 0, sensor_token=MISSING)),
    ("REF016", "log", lambda r: set_field(r, 0, vehicle_token=MISSING)),
    ("REF017", "log", lambda r: set_field(r, 0, map_token=None)),
    ("REF018", "sample_annotation", lambda r: set_field(r, 0, visibility_token=MISSING)),
    ("REF019", "object_ann", lambda r: set_field(r, 0, category_token=MISSING)),
    ("REF020", "keypoint", lambda r: set_field(r, 0, category_tokens=[MISSING])),
    ("REF021", "traffic_light", lambda r: set_field(r, 0, object_ann_token=MISSING)),
    ("REF022", "route", lambda r: set_field(r, 0, map_token=MISSING)),
    ("REF023", "scenario", lambda r: set_field(r, 0, log_token=MISSING)),
    ("REF024", "caption", lambda r: set_field(r, 0, scenario_token=MISSING)),
    ("REF025", "sensor", lambda r: _lidar(r, source_channels=["CAM_FRONT"])),
    ("REF107", "sample", lambda r: set_field(r, 0, next=r[2]["token"])),
    ("REF108", "sample_data", lambda r: set_field(r, 0, next=r[3]["token"])),
    ("REF204", "sample_data", lambda r: set_field(r, 0, filename="data/CAM_FRONT/other.mp4")),
    ("REF205", "sensor", lambda r: (r[1]["lidar"]["fields"][3].update(dtype="float64"), r)[1]),
    (
        "REF206",
        "sample_data",
        lambda r: [dict(x, num_points=99) if x["num_points"] else x for x in r],
    ),
    ("REF207", "map", lambda r: set_field(r, 0, sha256="0" * 64)),
    ("REF302", "instance", lambda r: set_field(r, 0, map_element={"id": 99999, "type": "way"})),
    ("REF303", "traffic_light", lambda r: set_field(r, 0, regulatory_element_id=99999)),
    (
        "REF304",
        "route",
        lambda r: set_field(
            r, 0, segments=[{"preferred_primitive_id": 99999, "primitive_ids": [99999]}]
        ),
    ),
    ("REF305", "sensor", lambda r: _lidar(r, source_channels=["LIDAR_TOP"])),
]


@pytest.mark.parametrize(("rule", "table", "change"), CASES, ids=[case[0] for case in CASES])
def test_reference_rule_fails(tmp_path: Path, rule: str, table: str, change) -> None:
    sample = SampleCopy(tmp_path)
    sample.edit(table, change)
    report = sample.reports()[rule]
    assert report.is_failed(), report


def test_ref208_point_label_file(tmp_path: Path) -> None:
    """The label file has one row group per frame with the frame's point count, and exists."""
    sample = SampleCopy(tmp_path / "count")
    sample.write_labels([[0] * 7, None, None])
    (reason,) = sample.reports()["REF208"].reasons
    assert "differ in number on frames [0]" in reason

    sample = SampleCopy(tmp_path / "frames")
    sample.write_labels([[0] * 8, None])
    (reason,) = sample.reports()["REF208"].reasons
    assert "2 label row groups" in reason

    sample = SampleCopy(tmp_path / "missing")
    (sample.root / "annotation/lidarseg/LIDAR_TOP.parquet").unlink()
    reports = sample.reports()
    assert "File not found" in reports["REF203"].reasons[0]
    for rule in ("REF208", "REC029", "REF306"):  # the rules that read the file skip it
        assert reports[rule].is_passed(strict=True), rule

    sample = SampleCopy(tmp_path / "columns")
    schema = pa.schema([("label", pa.int32()), ("instance", pa.int16())])
    with pq.ParquetWriter(sample.root / "annotation/lidarseg/LIDAR_TOP.parquet", schema) as writer:
        for labels in ([0] * 8, [None] * 8, [None] * 8):
            writer.write_table(pa.table([labels, labels], schema=schema))
    (reason,) = sample.reports()["REF208"].reasons
    assert "label columns [('label', 'int32'), ('instance', 'int16')]" in reason


def test_ref208_records_and_labeled_frames(tmp_path: Path) -> None:
    """The frames with a `lidarseg` record are the labeled ones of the label file."""
    sample = SampleCopy(tmp_path / "no_record")
    sample.write_labels([[0] * 8, [1] * 8, None])
    (reason,) = sample.reports()["REF208"].reasons
    assert "frames [1] have labels but no LidarSeg record" in reason

    sample = SampleCopy(tmp_path / "no_labels")
    sample.write_labels([None, None, None])
    (reason,) = sample.reports()["REF208"].reasons
    assert "frames [0] have a LidarSeg record but no labels" in reason

    sample = SampleCopy(tmp_path / "twice")
    sample.edit("lidarseg", lambda r: r + [dict(r[0], token="lidarseg1")])
    (reason,) = sample.reports()["REF208"].reasons
    assert reason == "LidarSeg lidarseg1: SampleData lidar0 has another one"

    sample = SampleCopy(tmp_path / "camera")
    sample.edit("lidarseg", lambda r: set_field(r, 0, sample_data_token="cam0"))
    reasons = sample.reports()["REF208"].reasons
    assert reasons[0] == "LidarSeg lidarseg0: not of a LiDAR frame"


def test_ref208_frame_without_points(tmp_path: Path) -> None:
    """A frame without points has the same label rows labeled or not: it is not compared."""
    sample = SampleCopy(tmp_path)
    schema = pa.schema([("label", pa.uint8()), ("instance", pa.int16())])
    with pq.ParquetWriter(sample.root / "annotation/lidarseg/LIDAR_TOP.parquet", schema) as writer:
        for labels in ([], [None] * 8, [None] * 8):
            writer.write_table(pa.table([labels, labels], schema=schema))
    (reason,) = sample.reports()["REF208"].reasons  # only the count: frame 0 has 8 points
    assert "differ in number on frames [0]" in reason


def test_lidarseg_rules_skip_without_table(tmp_path: Path) -> None:
    """Without a `lidarseg` table the 0.x rules kept for it are skipped, and nothing fails."""
    sample = SampleCopy(tmp_path)
    (sample.root / "annotation/lidarseg.json").unlink()
    shutil.rmtree(sample.root / "annotation/lidarseg")
    sample.edit("manifest", _without_point_labels)
    reports = sample.reports()
    assert reports["REF012"].is_skipped() and reports["REF203"].is_skipped()
    assert not [rule for rule, report in reports.items() if report.is_failed()]


def _without_point_labels(manifest: dict) -> dict:
    del manifest["tables"]["lidarseg"]
    manifest["assets"] = [a for a in manifest["assets"] if "lidarseg" not in a["path"]]
    manifest["capabilities"]["tasks"].remove("segmentation3d")
    return manifest


def test_ref208_point_label_location(tmp_path: Path) -> None:
    """Point labels are the channel's file under `annotation/lidarseg/`, and no other file is
    there."""
    sample = SampleCopy(tmp_path / "elsewhere")
    shutil.copy(
        sample.root / "annotation/lidarseg/LIDAR_TOP.parquet", sample.root / "data/l.parquet"
    )
    sample.edit("lidarseg", lambda r: set_field(r, 0, filename="data/l.parquet"))
    reports = sample.reports()
    reasons = reports["REF208"].reasons
    assert reasons[0].endswith("is the point labels of no LidarSeg")
    assert "not 'annotation/lidarseg/LIDAR_TOP.parquet'" in reasons[1]
    assert reports["REC029"].is_passed(strict=True) and reports["REF306"].is_passed(strict=True)

    sample = SampleCopy(tmp_path / "folder")
    (sample.root / "annotation/lidarseg/LIDAR_TOP.parquet").unlink()
    (sample.root / "annotation/lidarseg/LIDAR_TOP.parquet").mkdir()
    reports = sample.reports()
    assert reports["REF208"].reasons == ["LidarSeg lidarseg0: 'filename' is a folder"]
    assert reports["REC029"].is_passed(strict=True) and reports["REF306"].is_passed(strict=True)

    sample = SampleCopy(tmp_path / "unowned")
    sample.edit("lidarseg", lambda r: [])
    (reason,) = sample.reports()["REF208"].reasons
    assert reason == "annotation/lidarseg/LIDAR_TOP.parquet is the point labels of no LidarSeg"


def test_ref306_point_labels(tmp_path: Path) -> None:
    """A point `label` value that no category index has fails."""
    sample = SampleCopy(tmp_path)
    sample.write_labels([[7] * 8] * 3)
    report = sample.reports()["REF306"]
    assert report.is_failed() and "'label' values [7]" in report.reasons[0]

    sample.write_labels([[1] * 8] * 3, instance=5)
    report = sample.reports()["REF306"]
    assert report.is_failed() and "'instance' values [5]" in report.reasons[0]
