from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from t4_devkit.common.t4pack import delete_loose_frames, pack_directory
from t4_devkit.sanity.context import SanityContext
from t4_devkit.sanity.reference.ref001 import REF001
from t4_devkit.sanity.reference.ref002 import REF002
from t4_devkit.sanity.reference.ref003 import REF003
from t4_devkit.sanity.reference.ref004 import REF004
from t4_devkit.sanity.reference.ref005 import REF005
from t4_devkit.sanity.reference.ref006 import REF006
from t4_devkit.sanity.reference.ref007 import REF007
from t4_devkit.sanity.reference.ref008 import REF008
from t4_devkit.sanity.reference.ref009 import REF009
from t4_devkit.sanity.reference.ref010 import REF010
from t4_devkit.sanity.reference.ref011 import REF011
from t4_devkit.sanity.reference.ref012 import REF012
from t4_devkit.sanity.reference.ref013 import REF013
from t4_devkit.sanity.reference.ref014 import REF014, _traffic_light_ids
from t4_devkit.sanity.reference.ref201 import REF201
from t4_devkit.sanity.reference.ref202 import REF202

# Sample dataset root (non-versioned)
SAMPLE_ROOT = Path(__file__).parent.parent.joinpath("sample", "t4dataset")
ANNOTATION_DIR = SAMPLE_ROOT / "annotation"


def _copy_dataset(dst_root: Path) -> Path:
    """Copy the entire sample dataset tree into a destination root."""
    shutil.copytree(SAMPLE_ROOT, dst_root)
    return dst_root


def _load_json(path: Path) -> list[dict]:
    return json.loads(path.read_text(encoding="utf-8"))


def _dump_json(path: Path, records: list[dict]) -> None:
    path.write_text(json.dumps(records, indent=2), encoding="utf-8")


def _context(root: Path) -> SanityContext:
    return SanityContext.from_path(root.as_posix())


# ---------------------------------------------------------------------------
# Helper mutations for record reference failures
# ---------------------------------------------------------------------------


def _mutate_single_value(records: list[dict], key: str, new_value: str) -> list[dict]:
    """Replace the first record's key value with new_value (assuming key exists)."""
    mutated = [dict(r) for r in records]
    if mutated:
        mutated[0][key] = new_value
    return mutated


def _ensure_is_valid(records: list[dict]) -> list[dict]:
    """Add 'is_valid': True to all records if missing (for REF005 additional condition)."""
    out = []
    for r in records:
        nr = dict(r)
        nr.setdefault("is_valid", True)
        out.append(nr)
    return out


# ---------------------------------------------------------------------------
# PASS (valid references) tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "checker_cls",
    [
        REF001,
        REF002,
        REF003,
        REF004,
        REF006,
        REF007,
        REF008,
        REF009,
        REF010,
        REF011,
        REF012,
        REF013,
        REF014,
        REF201,
        REF202,
    ],
)
def test_reference_checkers_pass(checker_cls: type) -> None:
    """Check that reference-related checkers pass (or have no failures) on the sample dataset."""
    checker = checker_cls()
    report = checker(_context(SAMPLE_ROOT))
    # All are ERROR severity; a passed report should have no reasons.
    assert report.is_passed(strict=True), f"{checker_cls.__name__} expected to pass"
    if not report.is_skipped():
        assert report.reasons is None, f"{checker_cls.__name__} should have no reasons when passed"


def test_ref005_pass_with_is_valid(tmp_path: Path) -> None:
    """REF005 requires 'is_valid' field; augment sample_data.json."""
    # Copy dataset and inject is_valid=True to each sample_data record
    root = _copy_dataset(tmp_path / "dataset_ref005_pass")
    sd_path = root / "sample" / "t4dataset" / "annotation" / "sample_data.json"
    # In copied layout _copy_dataset copies SAMPLE_ROOT into root; SAMPLE_ROOT already ends with 't4dataset'
    # So annotation directory path is root/'annotation'.
    if not sd_path.exists():  # adjust if directory structure differs
        sd_path = root / "annotation" / "sample_data.json"
    records = _load_json(sd_path)
    _dump_json(sd_path, _ensure_is_valid(records))
    checker = REF005()
    report = checker(_context(root))
    assert report.is_passed(strict=True)
    assert report.reasons is None


def test_ref012_skipped_on_missing_sources() -> None:
    """REF012 should be skipped because lidarseg.json is optional and absent."""
    checker = REF012()
    report = checker(_context(SAMPLE_ROOT))
    assert report.is_skipped(), "REF012 should be skipped when source/target file missing"


@pytest.mark.parametrize(
    "checker_cls, reference_key, object_ann_index",
    [
        (REF010, "first_annotation_token", 0),
        (REF011, "last_annotation_token", 1),
    ],
)
def test_instance_annotation_reference_uses_existing_target_when_one_target_missing(
    checker_cls: type,
    reference_key: str,
    object_ann_index: int,
    tmp_path: Path,
) -> None:
    """REF010/REF011 should read existing targets when sample_annotation.json is absent."""
    root = _copy_dataset(tmp_path / f"dataset_{checker_cls.__name__}_missing_sample_ann")
    ann_dir = root / "annotation"
    if not ann_dir.exists():
        ann_dir = root / "sample" / "t4dataset" / "annotation"

    object_ann_records = _load_json(ann_dir / "object_ann.json")
    instance_records = _load_json(ann_dir / "instance.json")
    for index, record in enumerate(instance_records):
        object_ann = object_ann_records[(index + object_ann_index) % len(object_ann_records)]
        record[reference_key] = object_ann["token"]
    _dump_json(ann_dir / "instance.json", instance_records)
    (ann_dir / "sample_annotation.json").unlink()

    checker = checker_cls()
    report = checker(_context(root))

    assert report.is_passed(strict=True)
    assert report.reasons is None


# ---------------------------------------------------------------------------
# FAIL (invalid references) tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "checker_cls, filename, key_to_mutate, invalid_token",
    [
        (REF001, "scene.json", "log_token", "invalid_log_token"),
        (REF002, "scene.json", "first_sample_token", "invalid_first_sample"),
        (REF003, "scene.json", "last_sample_token", "invalid_last_sample"),
        (REF004, "sample.json", "scene_token", "invalid_scene_token"),
        (REF006, "sample_data.json", "ego_pose_token", "invalid_ego_pose_token"),
        (REF007, "sample_data.json", "calibrated_sensor_token", "invalid_calibrated_sensor_token"),
        (REF008, "calibrated_sensor.json", "sensor_token", "invalid_sensor_token"),
        (REF009, "instance.json", "category_token", "invalid_category_token"),
        (REF010, "instance.json", "first_annotation_token", "invalid_annotation_token"),
        (REF011, "instance.json", "last_annotation_token", "invalid_annotation_token"),
    ],
)
def test_reference_checkers_fail(
    checker_cls: type,
    filename: str,
    key_to_mutate: str,
    invalid_token: str,
    tmp_path: Path,
) -> None:
    """Create a mutated dataset with one invalid reference and assert the checker fails."""
    root = _copy_dataset(tmp_path / f"dataset_{checker_cls.__name__}_fail")
    # Adjust annotation path depending on copy layout
    ann_dir = root / "annotation"
    if not ann_dir.exists():
        # If _copy_dataset nested t4dataset under root
        ann_dir = root / "sample" / "t4dataset" / "annotation"
    target_file = ann_dir / filename
    records = _load_json(target_file)
    mutated = _mutate_single_value(records, key_to_mutate, invalid_token)
    # For sample_data invalid tests ensure is_valid exists (except those not involving REF005)
    if filename == "sample_data.json":
        mutated = _ensure_is_valid(mutated)
    _dump_json(target_file, mutated)

    checker = checker_cls()
    report = checker(_context(root))
    assert not report.is_passed(
        strict=True
    ), f"{checker_cls.__name__} should fail with invalid reference"
    assert report.reasons, "Failed report must include reasons"
    # Confirm invalid token mentioned somewhere
    assert any(invalid_token in r for r in report.reasons), "Invalid token should appear in reasons"


def test_ref005_fail_invalid_sample_reference(tmp_path: Path) -> None:
    """REF005 failure by breaking sample_data.sample_token while ensuring is_valid field exists."""
    root = _copy_dataset(tmp_path / "dataset_ref005_fail")
    ann_dir = root / "annotation"
    if not ann_dir.exists():
        ann_dir = root / "sample" / "t4dataset" / "annotation"

    sd_path = ann_dir / "sample_data.json"
    records = _load_json(sd_path)
    # ensure is_valid and mutate first sample_token
    mutated = _ensure_is_valid(records)
    if mutated:
        mutated[0]["sample_token"] = "nonexistent_sample_token"
    _dump_json(sd_path, mutated)

    checker = REF005()
    report = checker(_context(root))
    assert not report.is_passed(strict=True)
    assert report.reasons
    assert any("nonexistent_sample_token" in r for r in report.reasons)


def test_ref014_fail_invalid_primitive_ids(tmp_path: Path) -> None:
    """Check that REF014 rejects an ID belonging to a non-traffic-light primitive."""

    osm = """<osm version="0.6">
      <node id="1" lat="0.0" lon="0.0"/>
      <node id="2" lat="0.0" lon="0.0001"/>
      <node id="3" lat="0.0" lon="0.0002"/>

      <way id="100">
        <nd ref="1"/>
        <nd ref="2"/>
        <tag k="type" v="traffic_light"/>
      </way>

      <way id="200">
        <nd ref="2"/>
        <nd ref="3"/>
        <tag k="type" v="stop_line"/>
      </way>
    </osm>"""

    root = _copy_dataset(tmp_path / "dataset_ref014_fail")
    (root / "map" / "lanelet2_map.osm").write_text(osm, encoding="utf-8")

    instance_token = _load_json(root / "annotation" / "instance.json")[0]["token"]
    invalid_primitive_id = "200"
    _dump_json(
        root / "annotation" / "traffic_light.json",
        [
            {
                "token": "traffic_light_token",
                "instance_token": instance_token,
                "primitive_id": invalid_primitive_id,
            }
        ],
    )

    checker = REF014()
    report = checker(_context(root))

    assert not report.is_passed(strict=True)
    assert report.reasons
    assert any(invalid_primitive_id in reason for reason in report.reasons)


def test_ref014_normalizes_integer_way_ids(monkeypatch: pytest.MonkeyPatch) -> None:
    """Normalize numeric Lanelet way IDs before comparing them with primitive_id strings."""

    class Way:
        id = 100
        tags = {"type": "traffic_light"}

    class Parser:
        ways = {100: Way()}

    monkeypatch.setattr(
        "t4_devkit.sanity.reference.ref014.LaneletParser",
        lambda *_args, **_kwargs: Parser(),
    )

    assert _traffic_light_ids("lanelet2_map.osm") == {"100"}


def test_ref201_fail_missing_filename(tmp_path: Path) -> None:
    """Mutate sample_data.json to point to a missing file for REF201."""
    root = _copy_dataset(tmp_path / "dataset_ref013_fail")
    ann_dir = root / "annotation"
    if not ann_dir.exists():
        ann_dir = root / "sample" / "t4dataset" / "annotation"
    sd_path = ann_dir / "sample_data.json"
    records = _load_json(sd_path)
    if records:
        records[0]["filename"] = "data/CAM_FRONT/does_not_exist.jpg"
    _dump_json(sd_path, records)

    checker = REF201()
    report = checker(_context(root))
    assert not report.is_passed(strict=True)
    assert report.reasons
    assert any("does_not_exist.jpg" in r for r in report.reasons)


def test_ref201_pass_packed_frames(tmp_path: Path) -> None:
    """REF201 passes if loose .pcd.bin frames are deleted but stored in their pack."""
    root = _copy_dataset(tmp_path / "dataset_ref201_packed")
    lidar_dir = root / "data" / "LIDAR_TOP"
    pack_directory(lidar_dir, level=1)
    delete_loose_frames(lidar_dir)
    assert not list(lidar_dir.glob("*.pcd.bin"))

    checker = REF201()
    report = checker(_context(root))
    assert report.is_passed(strict=True)


def test_ref201_fail_frame_missing_in_pack(tmp_path: Path) -> None:
    """REF201 fails if a deleted .pcd.bin frame is not stored in its pack."""
    root = _copy_dataset(tmp_path / "dataset_ref201_packed_fail")
    lidar_dir = root / "data" / "LIDAR_TOP"
    missing = max(lidar_dir.glob("*.pcd.bin"))
    missing.rename(tmp_path / missing.name)
    pack_directory(lidar_dir, level=1)
    delete_loose_frames(lidar_dir)

    checker = REF201()
    report = checker(_context(root))
    assert not report.is_passed(strict=True)
    assert list(report.reasons) == [f"File not found: data/LIDAR_TOP/{missing.name}"]


def test_ref202_fail_missing_info_filename(tmp_path: Path) -> None:
    """Add an info_filename pointing to a non-existing file to trigger REF202 failure."""
    root = _copy_dataset(tmp_path / "dataset_ref014_fail")
    ann_dir = root / "annotation"
    if not ann_dir.exists():
        ann_dir = root / "sample" / "t4dataset" / "annotation"
    sd_path = ann_dir / "sample_data.json"
    records = _load_json(sd_path)
    if records:
        records[0]["info_filename"] = "data/CAM_FRONT/missing_info.json"
    _dump_json(sd_path, records)

    checker = REF202()
    report = checker(_context(root))
    assert not report.is_passed(strict=True)
    assert report.reasons
    assert any("missing_info.json" in r for r in report.reasons)
