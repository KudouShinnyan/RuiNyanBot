#!/bin/sh
# 装自定义连接器到 ~/workspace/custom-connectors/，参数透传 install.py
exec python3 "$(dirname "$0")/install.py" "$@"
