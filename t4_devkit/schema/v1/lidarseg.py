from __future__ import annotations

from attrs import define, field, validators

from t4_devkit.schema.tables.base import SchemaBase, impossible_empty

from .annotation_type import AnnotationType
from .name import SchemaName
from .registry import SCHEMAS

__all__ = ["LidarSeg"]


@define(slots=False)
@SCHEMAS.register(SchemaName.LIDARSEG)
class LidarSeg(SchemaBase):
    """`lidarseg.json` dataclass.

    The point-wise (panoptic) labels of one LiDAR frame: a record per labeled frame, pointing to
    the frame and to the file its labels are in. A frame without a record has no point labels.

    The file is the point label file of the frame's channel,
    `annotation/lidarseg/<CHANNEL>.parquet`: every record of the channel names it, and the
    frame's labels are its row group `sample_data.frame_index`. For a channel stored as one
    point file per frame it is the frame's own file, `annotation/lidarseg/<CHANNEL>/<NAME>.bin`.
    `load_point_labels` reads either.

    Attributes:
        token (str): Unique record identifier.
        sample_data_token (str): Foreign key pointing to the labeled LiDAR frame.
        filename (str): Path of the point label file, relative to the dataset root.
        annotation_type (AnnotationType): How the labels were made.
        provenance (str | None): Vendor, model name and version, or tool.
    """

    sample_data_token: str = field(validator=(validators.instance_of(str), impossible_empty()))
    filename: str = field(validator=(validators.instance_of(str), impossible_empty()))
    annotation_type: AnnotationType = field(converter=AnnotationType)
    provenance: str | None = field(validator=validators.optional(validators.instance_of(str)))
