"""Nav2 autonomous navigation stack (no AMCL — the map comes from live SLAM).

Includes nav2_bringup's navigation_launch.py with the ASMaNA Nav2 parameters.
"""

import os

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, IncludeLaunchDescription
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch.substitutions import LaunchConfiguration


def generate_launch_description() -> LaunchDescription:
    pkg = get_package_share_directory("asmana_nav")
    nav2_bringup = get_package_share_directory("nav2_bringup")
    params_file = os.path.join(pkg, "config", "nav2_params.yaml")

    use_sim_time = LaunchConfiguration("use_sim_time")

    return LaunchDescription([
        DeclareLaunchArgument("use_sim_time", default_value="false"),
        IncludeLaunchDescription(
            PythonLaunchDescriptionSource(
                os.path.join(nav2_bringup, "launch", "navigation_launch.py")),
            launch_arguments={
                "use_sim_time": use_sim_time,
                "params_file": params_file,
                "autostart": "true",
            }.items(),
        ),
    ])
