#!/bin/bash

LOGDIR="/home/maestro/pytest/log"
mkdir -p "$LOGDIR"

# Wait until X server is ready
while ! xdpyinfo -display :0 >/dev/null 2>&1; do
    echo "$(date): Waiting for X server..." >> "$LOGDIR/device.log"
    sleep 1
done

# Wait until any ESP device appears
while true; do
    DEV=$(ls /dev/ttyACM* 2>/dev/null | head -n1)
    if [ -n "$DEV" ]; then
        echo "$(date): Found ESP device at $DEV" >> "$LOGDIR/device.log"
        break
    fi
    echo "$(date): Waiting for ESP device..." >> "$LOGDIR/device.log"
    sleep 1
done

# Activate virtualenv explicitly
source /home/maestro/pytest/mypy/bin/activate

# Start the GUI
exec python /home/maestro/pytest/pyqt.py >> "$LOGDIR/myapp.out.log" 2>> "$LOGDIR/myapp.err.log"
