#!/usr/bin/env bash
# 受信確認用: bash echo.sh [/topic]  (既定 /test_bool)
# relay (run_wsl.sh) と同じ環境にそろえてから echo する
cd "$(dirname "$0")"
[ -f /opt/ros/humble/setup.bash ] && source /opt/ros/humble/setup.bash
[ -f "$HOME/potato_ws/install/setup.bash" ] && source "$HOME/potato_ws/install/setup.bash"
unset RMW_IMPLEMENTATION
export ROS_LOCALHOST_ONLY="${ROS_LOCALHOST_ONLY:-1}"
ros2 daemon stop >/dev/null 2>&1
exec ros2 topic echo "${1:-/test_bool}"
