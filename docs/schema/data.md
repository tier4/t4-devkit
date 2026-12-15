# Sensor Data

## LiDAR Point Cloud

LiDAR directory contains point cloud data as the name of `<LIDAR_CONCAT>` or `<LIDAR_TOP>`:

```shell
data/
└── LIDAR_CONCAT
    ├── <FRAME_ID>.pcd.bin
    ...
```

By default, each file contains `(x, y, z, intensity, ring_idx(=-1))` as `float32` values, and location coordinates are given with respect to the ego vehicle coordinate system.

Some datasets can store additional `float32` features for each point, such as `return_type` or `timestamp`. In that case, `sample_data.info_filename` should point to a pointcloud metainfo JSON file that includes `num_pts_feats`, which describes the total number of `float32` fields in each point.

Point clouds can also be stored in the standard PCD format as `<FRAME_ID>.pcd`. In that case, the field layout is self-described by the PCD header with the same fields as the binary layout:

```shell
# .PCD v0.7 - Point Cloud Data file format
VERSION 0.7
FIELDS x y z intensity ring
SIZE 4 4 4 4 2
TYPE F F F F U
COUNT 1 1 1 1 1
WIDTH 297553
HEIGHT 1
VIEWPOINT 0.0 0.0 0.0 1.0 0.0 0.0 0.0
POINTS 297553
DATA binary
```

Field types follow [autoware_point_types](https://github.com/autowarefoundation/autoware_core/blob/main/common/autoware_point_types/include/autoware/point_types/types.hpp): `ring` is `uint16` and `return_type` is `uint8`, while `x/y/z/intensity` and `time_stamp` are `float32`. The exact layout is always self-described by the header.

Each file can be loaded using as follows:

```python
# Using NumPy
import numpy as np

def load_lidar_point_cloud(file_path, num_pts_feats: int = 5) -> np.ndarray:
    data = np.fromfile(file_path, dtype=np.float32)
    return data.reshape((-1, num_pts_feats))

# Using t4-devkit
from t4_devkit.dataclass import LidarPointCloud

def load_lidar_point_cloud_t4(file_path, metainfo_path: str | None = None) -> LidarPointCloud:
    return LidarPointCloud.from_file(file_path, metainfo_filepath=metainfo_path)
```

`LidarPointCloud.from_file()` and `SegmentationPointCloud.from_file()` accept both `.pcd.bin` and `.pcd` files. For binary (`.bin`) files, when `metainfo_filepath` is provided and the file exists, `t4-devkit` uses `num_pts_feats` from the metainfo JSON to reshape the binary pointcloud correctly. If the metainfo file is omitted or unavailable, `t4-devkit` falls back to the standard 5-feature layout. For `.pcd` files, the field layout is read from the PCD header instead.

Current `LidarPointCloud` and `SegmentationPointCloud` readers keep the first 4 dimensions `(x, y, z, intensity)` after reshaping. Additional point features are used to determine the row width and are not exposed in the returned point matrix.

Example pointcloud metainfo JSON:

```json
{
  "stamp": {
    "sec": 1710000000,
    "nanosec": 123456789
  },
  "num_pts_feats": 7,
  "sources": [
    {
      "sensor_token": "<SENSOR_TOKEN>",
      "idx_begin": 0,
      "length": 120000,
      "stamp": {
        "sec": 1710000000,
        "nanosec": 123456789
      }
    }
  ]
}
```

### Packed Pointcloud

The `.pcd.bin` frames of a 0.x channel can be packed into a single file next to the directory, `data/<CHANNEL>.pack`, with [`t4pack`](../cli/t4pack.md):

```shell
data/
├── LIDAR_CONCAT
│   ├── <FRAME_ID>.pcd.bin
│   ...
└── LIDAR_CONCAT.pack
```

When `<FRAME_ID>.pcd.bin` does not exist but `<CHANNEL>.pack` does, `load_pointcloud()` and `LidarPointCloud.from_file()` read the frame from the pack by its file name, so `sample_data.filename` does not need to change.
Therefore, the `.pcd.bin` files can be deleted after packing (`t4pack pack --delete-loose`), the sanity check `REF201` accepts a `.pcd.bin` frame stored in its pack, and [`t4migrate`](../cli/t4migrate.md) migrates a packed channel to the same Parquet file as the loose frames.

The pack (t4pack v1) stores each frame as an independently compressed zstd blob, followed by a JSON index of the frames:

```shell
magic b'T4PACK\x00\x01'
blob_0 .. blob_{N-1}            zstd(column_0 bytes | column_1 bytes | ...)
zstd(JSON index)                name, offset, size, n_points, dtypes per frame
<QQ index_offset index_size>    little-endian
magic
```

Points are stored column-major. `x, y, z` (and other float features) are byte-shuffled `float32`, so they round-trip bit-exact, while `intensity` and `ring` are stored as `uint8` and `int8`.
The column layout is chosen by `num_pts_feats` in the pointcloud metainfo JSON.

Each frame can also be loaded directly as follows:

```python
from t4_devkit.common.t4pack import PackReader

with PackReader("data/LIDAR_CONCAT.pack") as reader:
    points = reader.read_frame_by_name("00000.pcd.bin")  # (N, num_pts_feats) float32
```

## Camera Image

Camera directory contains raw images as the name of `<CAM_XXX>`:

```shell
data/
├── CAM_BACK
│   ├── <FRAME_ID>.jpg
│   ...
├── CAM_BACK_LEFT
├── CAM_BACK_RIGHT
├── CAM_FRONT
...
```

## Radar Object

Radar directory contains radar object tracks

```shell
data/
├── RADAR_BACK
│   ├── <FRAME_ID>.pcd
│   ...
├── RADAR_BACK_LEFT
├── RADAR_BACK_RIGHT
├── RADAR_FRONT
...
```

Each file is based on NuScenes radar data format as follows:

```shell
# .PCD v0.7 - Point Cloud Data file format
VERSION 0.7
FIELDS x y z dyn_prop id rcs vx vy vx_comp vy_comp is_quality_valid ambig_state x_rms y_rms invalid_state pdh0 vx_rms vy_rms
SIZE 4 4 4 1 2 4 4 4 4 4 1 1 1 1 1 1 1 1
TYPE F F F I I F F F F F I I I I I I I I
COUNT 1 1 1 1 1 1 1 1 1 1 1 1 1 1 1 1 1 1
WIDTH 112
HEIGHT 1
VIEWPOINT 0 0 0 1 0 0 0
POINTS 112
DATA binary
```

```python
from t4_devkit.dataclass import RadarPointCloud

def load_radar_point_cloud(file_path) -> RadarPointCloud:
    return RadarPointCloud.from_file(file_path)
```
