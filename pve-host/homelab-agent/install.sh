#!/bin/sh
# Instala/atualiza o homelab-agent no pve. Segredos em /etc/homelab-agent.env (não vem do git).
set -e
cd "$(dirname "$0")"
install -d /usr/local/lib/homelab-agent /var/lib/homelab-agent
install -m 644 agent.py confirm_hook.py /usr/local/lib/homelab-agent/
install -m 644 homelab-agent.service /etc/systemd/system/
[ -f /etc/homelab-agent.env ] || { umask 077; cat > /etc/homelab-agent.env <<'ENV'
AGENT_TOKEN=
ENV
echo "preencha /etc/homelab-agent.env"; }
systemctl daemon-reload
systemctl enable homelab-agent >/dev/null 2>&1
systemctl restart homelab-agent
systemctl --no-pager -l status homelab-agent | head -5
