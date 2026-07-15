cd /Users/brainstorm2/Claude/Projects/ASMaNA
source .venv/bin/activate

python -m asmana.realsense_camera          # sanity check: should stream 30/30 frames

git switch 3d-point-cloud
python -m asmana.capture_point_cloud       # live preview; [s] saves a .ply

git switch point-cloud-visualization
python -m asmana.live_point_cloud          # real-time 3D point cloud window