from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any, Callable

import pyarrow as pa
import pyarrow.parquet as pq

from t4_devkit.sanity import sanity_check

SAMPLE_ROOT = Path(__file__).parent / "sample"
SAMPLE_V0 = SAMPLE_ROOT / "t4dataset"
SAMPLE_V1 = SAMPLE_ROOT / "t4dataset_v1"


class SampleCopy:
    """A writable copy of a sample dataset, for tests that change or break it.

    Examples:
        >>> sample = SampleCopy(tmp_path)  # the 1.0 sample, as `<tmp_path>/sample`
        >>> sample.edit("scene", lambda records: SampleCopy.set_field(records, 0, nbr_samples=5))
        >>> sample.reports()["REC012"].is_failed()
        True
    """

    def __init__(self, tmp_path: Path, source: Path = SAMPLE_V1, name: str = "sample") -> None:
        """
        Args:
            tmp_path (Path): Directory to copy into.
            source (Path, optional): Sample to copy, the 1.0 sample by default.
            name (str, optional): Folder name; "sample" is the 1.0 sample's `dataset_id`.
        """
        self.root = tmp_path / name
        shutil.copytree(source, self.root)

    def read(self, table: str) -> Any:
        """Return a table (or "manifest") as stored."""
        return json.loads(self._path(table).read_text())

    def edit(self, table: str, change: Callable[[Any], Any]) -> None:
        """Replace a table (or "manifest") with `change(records)`."""
        self._path(table).write_text(json.dumps(change(self.read(table))))

    def reports(self, **kwargs: Any) -> dict[str, Any]:
        """Return the sanity reports by rule ID; `kwargs` go to `sanity_check`."""
        result = sanity_check(self.root.as_posix(), **kwargs)
        return {report.id: report for report in result.reports}

    def write_labels(
        self, frames: list[list[int | None] | None], instance: int | None = -1
    ) -> None:
        """Write the point label file of the 1.0 sample's LiDAR channel again.

        Args:
            frames (list[list[int | None] | None]): Labels per frame; None for a frame without
                labels (8 points, all null).
            instance (int | None, optional): `instance` value where a point has a label.
        """
        path = self.root / "annotation/lidarseg/LIDAR_TOP.parquet"
        schema = pa.schema([("label", pa.uint8()), ("instance", pa.int16())])
        with pq.ParquetWriter(path, schema) as writer:
            for labels in frames:
                labels = [None] * 8 if labels is None else labels
                instances = [None if label is None else instance for label in labels]
                writer.write_table(pa.table([labels, instances], schema=schema))

    @staticmethod
    def set_field(records: list[dict], position: int, **fields: Any) -> list[dict]:
        """Return the records with `fields` set on the record at `position`."""
        records[position].update(fields)
        return records

    def _path(self, table: str) -> Path:
        if table == "manifest":
            return self.root / "manifest.json"
        return self.root / "annotation" / f"{table}.json"
