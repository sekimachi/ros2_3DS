#!/usr/bin/env bash
cd "$(dirname "$0")"
[ -f /opt/ros/humble/setup.bash ] && source /opt/ros/humble/setup.bash
[ -f "$HOME/potato_ws/install/setup.bash" ] && source "$HOME/potato_ws/install/setup.bash"
unset RMW_IMPLEMENTATION
# mirrored WSLではマルチキャスト発見がずれて topic list に出ないことがある。
# 既定はlocalhost発見にそろえる。LANの別PCのノードと通信したいときは
# ROS_LOCALHOST_ONLY=0 bash run_wsl.sh (echo側も0にそろえる)
export ROS_LOCALHOST_ONLY="${ROS_LOCALHOST_ONLY:-1}"
exec python3 relay_3ds.py
