#!/bin/bash
set -e
cat > /etc/systemd/system/fmgbridge.service <<'EOF'
[Unit]
Description=FMG bridge (armband link + intent forwarding)
After=network.target

[Service]
User=root
Environment=HOME=/root
ExecStart=/usr/bin/python3 /root/grasp/fmg_bridge.py
Restart=always
RestartSec=2
# Process death does not drop the BlueZ ACL connection; without this the band
# thinks it still has a client and stops advertising after every restart.
ExecStopPost=/usr/bin/bluetoothctl disconnect 8C:45:98:8A:76:FD

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable fmgbridge
systemctl restart fmgbridge
sleep 1
systemctl is-active fmgbridge
