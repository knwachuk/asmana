"""2D SLAM with slam_toolbox (online, asynchronous).

Consumes /scan (from pointcloud_to_laserscan) and publishes /map plus the
map -> odom transform. Requires an external odom -> base_link transform (wheel
odometry or a visual-inertial odometry source).
"""

import os

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node


def generate_launch_description() -> LaunchDescription:
    pkg = get_package_share_directory("asmana_nav")
    slam_params = os.path.join(pkg, "config", "slam_toolbox.yaml")
    use_sim_time = LaunchConfiguration("use_sim_time")

    return LaunchDescription([
        DeclareLaunchArgument("use_sim_time", default_value="false"),
        Node(
            package="slam_toolbox",
            executable="async_slam_toolbox_node",
            name="slam_toolbox",
            output="screen",
            parameters=[slam_params, {"use_sim_time": use_sim_time}],
        ),
    ])
