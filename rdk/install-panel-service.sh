#!/bin/bash
set -e
cat > /etc/systemd/system/panel.service <<'EOF'
[Unit]
Description=Unified grasp demo panel (proxy to :8080-8082)
After=network.target

[Service]
User=root
Environment=HOME=/root
ExecStart=/usr/bin/python3 /root/grasp/panel.py
Restart=always
RestartSec=2

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable panel
systemctl restart panel
sleep 1
systemctl is-active panel
