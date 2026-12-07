#!/bin/bash
set -e
cat > /etc/systemd/system/dualpump.service <<'EOF'
[Unit]
Description=Dual-pump pneumatic test bench (528 intake + 370 exhaust)
After=network.target

[Service]
User=root
Environment=HOME=/root
ExecStart=/usr/bin/python3 /root/grasp/dual_pump.py
Restart=always
RestartSec=2

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable dualpump
systemctl restart dualpump
sleep 1
systemctl is-active dualpump
