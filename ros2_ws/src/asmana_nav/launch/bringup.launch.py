"""ASMaNA top-level bringup: RealSense -> LaserScan -> SLAM -> Nav2.

Pipeline
--------
  realsense2_camera            depth/color + PointCloud2
     |
  pointcloud_to_laserscan      PointCloud2 -> /scan  (a synthetic 2D laser)
     |
  slam_toolbox                 /scan -> /map (+ map->odom TF)
     |
  nav2                         autonomous navigation on the live map

Prerequisite
------------
An external ``odom -> base_link`` transform (wheel odometry or visual-inertial
odometry) MUST be provided by the robot base; SLAM and Nav2 depend on it. A
static ``base_link -> camera_link`` transform is published here (override the
`cam_*` args for your mounting).

Example
-------
    ros2 launch asmana_nav bringup.launch.py
    ros2 launch asmana_nav bringup.launch.py rviz:=true
"""

import os

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import (DeclareLaunchArgument, IncludeLaunchDescription)
from launch.conditions import IfCondition
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node


def generate_launch_description() -> LaunchDescription:
    pkg = get_package_share_directory("asmana_nav")
    launch_dir = os.path.join(pkg, "launch")
    p2l_params = os.path.join(pkg, "config", "pointcloud_to_laserscan.yaml")
    rviz_config = os.path.join(pkg, "config", "asmana.rviz")

    use_sim_time = LaunchConfiguration("use_sim_time")
    rviz = LaunchConfiguration("rviz")

    args = [
        DeclareLaunchArgument("use_sim_time", default_value="false"),
        DeclareLaunchArgument("rviz", default_value="false",
                              description="Launch RViz2 with the ASMaNA view."),
        # Static camera mount (base_link -> camera_link). Override for your rig.
        DeclareLaunchArgument("cam_x", default_value="0.15"),
        DeclareLaunchArgument("cam_y", default_value="0.0"),
        DeclareLaunchArgument("cam_z", default_value="0.20"),
    ]

    def incl(name):
        return IncludeLaunchDescription(
            PythonLaunchDescriptionSource(os.path.join(launch_dir, name)),
            launch_arguments={"use_sim_time": use_sim_time}.items(),
        )

    static_tf = Node(
        package="tf2_ros",
        executable="static_transform_publisher",
        name="base_to_camera",
        arguments=[
            LaunchConfiguration("cam_x"), LaunchConfiguration("cam_y"),
            LaunchConfiguration("cam_z"), "0", "0", "0",
            "base_link", "camera_link",
        ],
    )

    pointcloud_to_laserscan = Node(
        package="pointcloud_to_laserscan",
        executable="pointcloud_to_laserscan_node",
        name="pointcloud_to_laserscan",
        parameters=[p2l_params, {"use_sim_time": use_sim_time}],
        remappings=[
            ("cloud_in", "/camera/camera/depth/color/points"),
            ("scan", "/scan"),
        ],
    )

    rviz_node = Node(
        package="rviz2",
        executable="rviz2",
        name="rviz2",
        arguments=["-d", rviz_config],
        condition=IfCondition(rviz),
        output="screen",
    )

    return LaunchDescription(args + [
        static_tf,
        incl("realsense.launch.py"),
        pointcloud_to_laserscan,
        incl("slam.launch.py"),
        incl("navigation.launch.py"),
        rviz_node,
    ])
