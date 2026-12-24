# Sensor Data 1.0

Each sensor channel is stored as a single file, `data/<CHANNEL>/<CHANNEL>.<FORMAT>`. A frame is addressed by `sample_data.filename` (the file) and `sample_data.frame_index` (the frame inside it), starting at 0.

How the file is written is described on the channel's `sensor` row (`camera.video` or `lidar.container`, see [Schema Tables](./table.md#sensor)).

## Camera

One intra-only AV1 video per channel:

```shell
data/
└── CAM_FRONT/
    └── CAM_FRONT.mp4
```

| Setting         | Value                                                              |
| --------------- | ------------------------------------------------------------------ |
| Container       | MP4                                                                |
| Codec           | AV1, encoded with SVT-AV1 (preset 6, CRF 26)                       |
| Frame types     | Intra-only: every frame is a keyframe (`-g 1`)                     |
| Pixel format    | `yuv420p`, full range, BT.601                                      |
| Track timescale | Equal to the frame rate, so a frame's pts equals its `frame_index` |

Because every frame is a keyframe, any frame can be decoded without decoding its neighbours. Readers seek by `frame_index`.

Datasets can instead store one image file per frame (`.jpg` or `.png`): 0.x datasets migrated with `--keep-images`, or datasets written with per-frame storage. In that case `sensor.camera.video` is `null` and `sample_data.frame_index` is `null`.

## LiDAR

One Parquet file per channel, with one row group per frame:

```shell
data/
└── LIDAR_CONCAT/
    └── LIDAR_CONCAT.parquet
```

- Columns are the point fields listed in `sensor.lidar.fields`, in that order, e.g. `x, y, z, intensity, ring`.
- Each row is one point. Row group `frame_index` holds all points of that frame.
- Compression is lossless (zstd), so values are bit-exact.
- Frame of reference is given in `sensor.lidar.frame_id` (`base_link` by default).

### Point-wise Labels

Point-wise (panoptic) labels of a LiDAR channel are stored in their own file, not in the point file. The [`lidarseg`](./table.md#lidarseg) table has one record per labeled frame, which points to the frame (`sample_data_token`) and names the file (`filename`); `manifest.json` lists `segmentation3d` in `capabilities.tasks`:

```shell
annotation/
├── lidarseg.json
└── lidarseg/
    └── LIDAR_CONCAT.parquet
```

A channel has one point label file, `annotation/lidarseg/<CHANNEL>.parquet`, named by every `lidarseg` record of the channel. It has two columns:

| Column     | Type    | Value                                                                                         |
| ---------- | ------- | --------------------------------------------------------------------------------------------- |
| `label`    | `uint8` | [`category.index`](./table.md#category) of the point's category; `0` for unpainted points     |
| `instance` | `int16` | [`instance.index`](./table.md#instance) of the point's object; `-1` for points with no object |

It is laid out like the point file, and matched with it by position:

- One row group per frame of the channel: row group `sample_data.frame_index` holds the labels of the frame's points.
- One row per point, in the row order of the point file. There is no point index column.
- A frame with a `lidarseg` record has a value for every point. A frame without one (for example, a non-key frame) has `null` in both columns for every point, so every row group has the point count of its frame.

Each column reserves one value:

- `label` `0` is the `unpainted` category: points the annotator did not label. When point-wise labels are present, `category.json` has a category named `unpainted` with `index` `0`.
- `instance` `-1` means no object: points of categories without `is_thing` (road, vegetation) and unpainted points. `instance.index` runs from `0` to `32767`.

`load_point_labels(<root>/<lidarseg.filename>, frame_index=<sample_data.frame_index>)` reads the labels of a frame.

The labels are a separate file so that changing them changes no sensor file: a new dataset version with new labels has a new point label file, and the same point file (see [New Versions](./index.md#new-versions)). The point label file is listed in `manifest.json` `assets` like a sensor file.

The 0.x `lidarseg` table is kept, with one file per channel in place of one file per frame, and with `instance`.

### Merged Sources

When `sensor.lidar.source_channels` is not empty, the channel merges several LiDARs and the file has two extra columns, listed in `sensor.lidar.fields` like any other field:

| Column             | Type    | Value                                                                |
| ------------------ | ------- | -------------------------------------------------------------------- |
| `source_index`     | `uint8` | [`sensor.index`](./table.md#sensor) of the LiDAR the point came from |
| `source_timestamp` | `int64` | Timestamp of that LiDAR's scan, in microseconds                      |

Each source LiDAR has its own `sensor` row (with its calibration) and no `sample_data`. Points are grouped by source, so both columns are runs of equal values and cost almost nothing to store.

This replaces the per-frame `.info` metainfo files of 0.x.

Datasets can instead store one `.bin`, `.pcd.bin` or `.pcd` file per frame: 0.x datasets loaded without migration or migrated with `--keep-pointclouds` (see [Sensor Data](../data.md)), or datasets written with per-frame storage. In that case `lidar.container.format` is `bin` or `pcd`, `lidar.container.path` is `null` and `sample_data.frame_index` is `null`. A `.bin` file has no header: its layout is `sensor.lidar.fields`. Merged sources need Parquet.

Point-wise labels of such a channel are one file per labeled frame, as in 0.x: the `filename` of the frame's `lidarseg` record is `annotation/lidarseg/<CHANNEL>/<name>.bin`, `<name>` being the name of the frame's point file up to its first dot (`data/LIDAR_CONCAT/00012.pcd.bin` has `annotation/lidarseg/LIDAR_CONCAT/00012.bin`). The file is one `uint8` `label` per point, in point order; there is no `instance` (every point is `-1`). A 0.x dataset loaded without migration keeps its 0.x label files, at the paths its `lidarseg` table gives.

## Radar

Each radar channel is one Parquet file, `data/<CHANNEL>/<CHANNEL>.parquet`, written like the LiDAR file: one row group per scan, in time order, with lossless `zstd` compression. `sample_data.frame_index` is the row group of a scan and `sample_data.num_points` its number of detections.

The file holds the detections as the sensor's decoder gives them. The columns are listed in `sensor.radar.fields`, so each radar model declares its own. Every model has `x`, `y` and `z`, the position of a detection in meters; the other columns are up to the model. Every column has a value on every detection: there are no nulls. Detections are stored in the radar's own coordinate frame (`sensor.radar.frame_id`) and are not transformed or motion compensated; `sensor.translation` and `sensor.rotation` give the radar's pose relative to `base_link`.

Only detections are stored. The object list some radars track internally is not.

For the Continental ARS548, the columns are the fields of Nebula's `PointARS548Detection`:

| Column                         | Type      | Description                                                       |
| ------------------------------ | --------- | ----------------------------------------------------------------- |
| `x`, `y`, `z`                  | `float32` | Position in the radar frame, in meters.                           |
| `azimuth`, `azimuth_std`       | `float32` | Azimuth angle and its standard deviation, in radians.             |
| `elevation`, `elevation_std`   | `float32` | Elevation angle and its standard deviation, in radians.           |
| `range`, `range_std`           | `float32` | Distance and its standard deviation, in meters.                   |
| `range_rate`, `range_rate_std` | `float32` | Radial velocity and its standard deviation, in meters per second. |
| `rcs`                          | `int8`    | Radar cross section, as the sensor reports it.                    |
| `measurement_id`               | `uint16`  | Id of the detection within the scan.                              |
| `positive_predictive_value`    | `uint8`   | Positive predictive value the sensor reports, 0 to 100.           |
| `classification`               | `uint8`   | Class the sensor gives the detection.                             |
| `multi_target_probability`     | `uint8`   | Multi-target probability the sensor reports, 0 to 100.            |
| `object_id`                    | `uint16`  | Object id the sensor gives the detection.                         |
| `ambiguity_flag`               | `uint8`   | Ambiguity flag the sensor reports, 0 to 100.                      |

The radar files of 0.x datasets are not part of 1.0 and are not read.
