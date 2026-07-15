"""Bring up the Intel RealSense camera with the point cloud enabled.

Publishes (default namespace /camera/camera):
  depth/color/points   sensor_msgs/PointCloud2  (used to synthesize a LaserScan)
  depth/image_rect_raw depth image
  color/image_raw      color image
"""

from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node


def generate_launch_description() -> LaunchDescription:
    use_sim_time = LaunchConfiguration("use_sim_time")

    return LaunchDescription([
        DeclareLaunchArgument("use_sim_time", default_value="false"),
        Node(
            package="realsense2_camera",
            executable="realsense2_camera_node",
            name="camera",
            namespace="camera",
            output="screen",
            parameters=[{
                "use_sim_time": use_sim_time,
                "enable_color": True,
                "enable_depth": True,
                "align_depth.enable": True,
                "pointcloud.enable": True,
                "depth_module.depth_profile": "640,480,30",
                "rgb_camera.color_profile": "640,480,30",
                # publish TF for the camera's optical frames
                "publish_tf": True,
                "tf_publish_rate": 10.0,
            }],
        ),
    ])
