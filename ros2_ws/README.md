# ASMaNA — ROS 2 Nav2 + SLAM (autonomous scene mapping and navigation)

A ROS 2 (Humble) scaffold that turns the Intel RealSense depth stream into
autonomous navigation:

```
realsense2_camera  ──► pointcloud_to_laserscan ──► slam_toolbox ──► Nav2
  depth/color            PointCloud2 → /scan        /scan → /map      plan & drive
  + PointCloud2                                      (+ map→odom TF)
```

`asmana_nav` is the package under [`src/asmana_nav`](src/asmana_nav).

## ⚠️ Status & requirements

- **Scaffold, not yet run.** ROS 2, the RealSense wrapper, SLAM, and Nav2 need
  **Linux** (arm64 to match the rest of the project). It was authored and
  statically checked (launch-file syntax, YAML, `package.xml`) but **not built
  or run** — there is no ROS 2 environment on the development Mac. Expect to
  tune frames, topics, and params on real hardware.
- **Odometry is required.** `slam_toolbox` and Nav2 need an `odom → base_link`
  transform. A camera alone does not provide it — supply wheel odometry from
  your mobile base, or add a visual-inertial odometry node (e.g. `rtabmap_ros`
  `rgbd_odometry`, or the RealSense IMU via `robot_localization`). The launch
  publishes only the static `base_link → camera_link` mount transform.

## Build

Use the container (recommended — pulls the whole ROS 2 stack):

```bash
# from repo root
docker build -f docker/Dockerfile.ros2 -t asmana:ros2 .
```

Or in an existing ROS 2 Humble workspace on Linux:

```bash
cd ros2_ws
rosdep install --from-paths src --ignore-src -r -y
colcon build --symlink-install
source install/setup.bash
```

## Run (arm64 Linux host, camera attached)

```bash
docker run --rm -it --privileged --network host --device /dev/bus/usb -v /dev:/dev \
    asmana:ros2 ros2 launch asmana_nav bringup.launch.py

# with RViz (needs X11 forwarding / a display):
#   ... ros2 launch asmana_nav bringup.launch.py rviz:=true
```

Then send a navigation goal (RViz "2D Goal Pose", or):

```bash
ros2 topic pub -1 /goal_pose geometry_msgs/PoseStamped '{header: {frame_id: map}, pose: {position: {x: 1.0, y: 0.0}, orientation: {w: 1.0}}}'
```

## Launch files

| File | Role |
| --- | --- |
| `bringup.launch.py` | Everything: static TF + camera + scan + SLAM + Nav2 (+ optional RViz). |
| `realsense.launch.py` | RealSense node with depth/color + point cloud. |
| `slam.launch.py` | `slam_toolbox` async online SLAM. |
| `navigation.launch.py` | Nav2 via `nav2_bringup` with `config/nav2_params.yaml`. |

## Config

| File | Tunes |
| --- | --- |
| `config/pointcloud_to_laserscan.yaml` | Height slice + FOV of the synthesized scan. |
| `config/slam_toolbox.yaml` | Frames, resolution, loop closure. |
| `config/nav2_params.yaml` | Controller (DWB), planner (NavFn), costmaps, behaviors. |
| `config/asmana.rviz` | Map / scan / point cloud / TF displays. |

Adjust the robot footprint (`robot_radius`), velocity limits, and the
`base_link → camera_link` mount (`cam_x/y/z` launch args) for your platform.
