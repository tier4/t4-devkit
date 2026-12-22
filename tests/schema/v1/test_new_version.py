from __future__ import annotations

import shutil
from pathlib import Path

import numpy as np
import pytest

from t4_devkit.common.io import load_point_labels
from t4_devkit.sanity import sanity_check
from t4_devkit.schema.v1 import NewVersion, SchemaName, load_dataset
from tests.helpers import SAMPLE_V0, SAMPLE_V1


def _source(tmp_path: Path) -> Path:
    """The 1.0 sample as `<tmp_path>/sample/0`, so that links stay on one file system."""
    root = tmp_path / "sample" / "0"
    shutil.copytree(SAMPLE_V1, root)
    return root


def test_new_version(tmp_path: Path) -> None:
    """Version 1 from version 0: data files hard-linked, an edited table written, the manifest
    carried over with a history entry, and the 1.0 rules pass."""
    source_root = _source(tmp_path)
    new = NewVersion(source_root, tmp_path / "sample" / "1", changes="test: descriptions edited")
    for category in new.tables[SchemaName.CATEGORY]:
        category.description = "edited"
    manifest = new.save()

    assert (manifest.version, manifest.created_at) == (1, new.source.manifest.created_at)
    (entry,) = manifest.history
    assert (entry.version, entry.from_version, entry.changes) == (1, 0, "test: descriptions edited")
    assert new.linked == len(manifest.assets) > 0
    for asset in manifest.assets:
        linked = (tmp_path / "sample" / "1" / asset.path).stat()
        assert linked.st_ino == (source_root / asset.path).stat().st_ino

    dataset = load_dataset(tmp_path / "sample" / "1")
    assert all(c.description == "edited" for c in dataset.tables[SchemaName.CATEGORY])
    reports = sanity_check((tmp_path / "sample").as_posix(), revision="1").reports
    assert not [report.id for report in reports if report.is_failed()]


def test_new_version_replaces_point_labels(tmp_path: Path) -> None:
    """New point labels are a new file in the new version: the previous version's label file
    stays as it was, and the point file stays the linked one."""
    source_root = _source(tmp_path)
    labels_path = "annotation/lidarseg/LIDAR_TOP.parquet"
    before = (source_root / labels_path).read_bytes()
    new = NewVersion(source_root, tmp_path / "sample" / "1", changes="test: point labels")
    path, _ = new.writer.write_point_labels(
        "LIDAR_TOP", [8, {"label": np.full(8, 2, dtype=np.uint8)}, 8]
    )
    (lidarseg,) = new.tables[SchemaName.LIDARSEG]
    lidarseg.sample_data_token = "lidar1"  # the labeled frame is now the second one
    manifest = new.save()

    assert path == labels_path
    assert (source_root / labels_path).read_bytes() == before
    new_root = tmp_path / "sample" / "1"
    assert load_point_labels(new_root / path, frame_index=0) is None
    labels = load_point_labels(new_root / path, frame_index=1)
    assert labels["label"].tolist() == [2] * 8 and labels["instance"].tolist() == [-1] * 8
    for asset in manifest.assets:
        same = (new_root / asset.path).stat().st_ino == (source_root / asset.path).stat().st_ino
        assert same == (asset.path != labels_path), asset.path
    reports = sanity_check((tmp_path / "sample").as_posix(), revision="1").reports
    assert not [report.id for report in reports if report.is_failed()]


def test_new_version_removes_point_labels(tmp_path: Path) -> None:
    """Removing the labels of a channel in a new version leaves the previous version's file."""
    source_root = _source(tmp_path)
    labels_path = "annotation/lidarseg/LIDAR_TOP.parquet"
    new = NewVersion(source_root, tmp_path / "sample" / "1", changes="test: no point labels")
    new.writer.remove_point_labels("LIDAR_TOP")
    new.tables[SchemaName.LIDARSEG].clear()
    manifest = new.save()

    assert (source_root / labels_path).exists()
    assert labels_path not in [asset.path for asset in manifest.assets]
    assert "lidarseg" not in manifest.tables
    assert "segmentation3d" not in [task.value for task in manifest.capabilities.tasks]
    reports = sanity_check((tmp_path / "sample").as_posix(), revision="1").reports
    assert not [report.id for report in reports if report.is_failed()]


def test_new_version_replaces_a_linked_file(tmp_path: Path) -> None:
    """A file copied over a linked one is a new file: the source version keeps its content."""
    source_root = _source(tmp_path)
    new = NewVersion(source_root, tmp_path / "sample" / "1", changes="test: asset replaced")
    path = new.source.manifest.assets[0].path
    before = (source_root / path).read_bytes()
    replacement = tmp_path / "replacement"
    replacement.write_bytes(b"replaced")
    new.writer.copy(replacement, path)

    assert (tmp_path / "sample" / "1" / path).read_bytes() == b"replaced"
    assert (source_root / path).read_bytes() == before


def test_new_version_takes_the_writer_schema_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The new version has the `schema_version` the writer writes, not the source's."""
    source_root = _source(tmp_path)
    new = NewVersion(source_root, tmp_path / "sample" / "1", changes="test")
    assert "schema_version" not in new.manifest_info()
    monkeypatch.setattr("t4_devkit.schema.v1.writer.SCHEMA_VERSION", "1.0.1")
    assert new.save().schema_version == "1.0.1"


def test_new_version_copied_with_given_version(tmp_path: Path) -> None:
    """`link=False` copies the files, the version can be given, and the history accumulates."""
    source_root = _source(tmp_path)
    NewVersion(source_root, tmp_path / "sample" / "1", changes="first").save()
    new = NewVersion(
        tmp_path / "sample" / "1",
        tmp_path / "sample" / "7",
        changes="second",
        version=7,
        link=False,
    )
    manifest = new.save()

    assert manifest.version == 7
    assert [(e.version, e.from_version, e.changes) for e in manifest.history] == [
        (1, 0, "first"),
        (7, 1, "second"),
    ]
    assert new.linked == 0
    for asset in manifest.assets:
        copied, original = tmp_path / "sample" / "7" / asset.path, source_root / asset.path
        assert copied.stat().st_ino != original.stat().st_ino
        assert copied.read_bytes() == original.read_bytes()


def test_new_version_needs_a_manifest(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="0.x"):
        NewVersion(SAMPLE_V0, tmp_path / "out", changes="x")
