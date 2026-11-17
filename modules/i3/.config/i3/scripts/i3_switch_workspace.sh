#!/bin/bash
set -euo pipefail

current_workspace=$(i3-msg -t get_workspaces | jq '.[] | select(.focused==true).name' | tr -d '"')
if [ "$current_workspace" != "$1" ]; then
    echo "$current_workspace" > /tmp/i3_prev_workspace
fi

i3-msg workspace "$1"
