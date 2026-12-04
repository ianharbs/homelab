#!/bin/bash
# Monta no host pve as pastas de config (sshfs) que o Samba do CT 102 expõe em
# \\192.168.10.20\ihome\configs. O CT 102 recebe /mnt/pve/configs via mp3 (bind, propagação shared).
# FUSE fica no HOST de propósito: sshfs dentro de CT com backup snapshot congela (incidente 29/10).
# Requisitos: sshfs; chave /root/.ssh/samba_configs autorizada no ianharbs dos CTs;
# id_rsa do pve autorizado no add-on Advanced SSH do HA. Idempotente.
set -euo pipefail
U=/etc/systemd/system
mkdir -p /etc/sshfs-samba /mnt/pve/configs
# HA conecta como root: mapeia root remoto -> ianharbs (1000) p/ o Samba poder gravar
echo "ianharbs:0" > /etc/sshfs-samba/ha-uidmap
echo "ianharbs:0" > /etc/sshfs-samba/ha-gidmap

cat > $U/mnt-pve-configs.mount <<'EOF'
[Unit]
Description=Pasta das configs (bind shared) p/ o Samba do CT 102
Before=pve-guests.service

[Mount]
What=/mnt/pve/configs
Where=/mnt/pve/configs
Type=none
Options=bind,shared

[Install]
WantedBy=local-fs.target
EOF

COMMON="UserKnownHostsFile=/root/.ssh/known_hosts_samba,BatchMode=yes,allow_other,reconnect,ServerAliveInterval=15,ServerAliveCountMax=3,ConnectTimeout=10,_netdev"
mk() { # nome origem opções
  mkdir -p /mnt/pve/configs/$1
  cat > $U/mnt-pve-configs-$1.mount <<EOF
[Unit]
Description=sshfs $2 (Samba CT 102 ihome/configs/$1)
Requires=mnt-pve-configs.mount
After=mnt-pve-configs.mount network-online.target
Wants=network-online.target

[Mount]
What=$2
Where=/mnt/pve/configs/$1
Type=fuse.sshfs
Options=$3,$COMMON
TimeoutSec=30

[Install]
WantedBy=remote-fs.target
EOF
}
K=IdentityFile=/root/.ssh/samba_configs
mk lxc101 ianharbs@192.168.10.10:/opt/docker $K
mk lxc102 ianharbs@192.168.10.20:/opt/docker $K
mk lxc103 ianharbs@192.168.10.30:/opt/docker $K
mk lxc104 ianharbs@192.168.10.40:/opt/docker $K
mk lxc105 ianharbs@192.168.10.50:/opt/docker $K
mk lxc107 ianharbs@192.168.10.70:/opt/docker $K
# CT 109 fica de fora de propósito (servidor público isolado, decisão de 01/12/2026)
# 108 e 200: conta ianharbs (uid 1000) sem senha e só SFTP (restrict,command="internal-sftp"); sem ACL recursiva,
# porque o PostgreSQL do 200 não sobe se a permissão da pasta de dados mudar
mk lxc108 ianharbs@192.168.10.80:/opt/docker $K
mk lxc200 ianharbs@192.168.10.100:/opt/docker $K
mk vm106 root@192.168.10.60:/homeassistant IdentityFile=/root/.ssh/id_rsa,idmap=file,uidfile=/etc/sshfs-samba/ha-uidmap,gidfile=/etc/sshfs-samba/ha-gidmap,nomap=ignore

# No boot os sshfs são tentados antes de os CTs ligarem (pve-guests vem depois) e unit .mount não tenta de novo:
# este timer inicia de novo só as que não estão ativas. Para desmontar de propósito: systemctl disable --now <unit>.
cat > $U/samba-configs-check.service <<'EOF'
[Unit]
Description=Remonta as configs do Samba (sshfs) que não estão ativas
After=network-online.target mnt-pve-configs.mount
Wants=network-online.target

[Service]
Type=oneshot
TimeoutStartSec=10min
ExecStart=/bin/bash -c 'for u in $$(systemctl list-unit-files "mnt-pve-configs-*.mount" --state=enabled --no-legend | cut -d" " -f1); do systemctl is-active -q "$$u" || systemctl start "$$u" || true; done'
EOF
cat > $U/samba-configs-check.timer <<'EOF'
[Unit]
Description=Confere as configs do Samba (sshfs) a cada 5 min

[Timer]
OnBootSec=2min
OnUnitInactiveSec=5min

[Install]
WantedBy=timers.target
EOF

systemctl daemon-reload
systemctl enable mnt-pve-configs.mount mnt-pve-configs-{lxc101,lxc102,lxc103,lxc104,lxc105,lxc107,lxc108,lxc200,vm106}.mount
# já montado à mão? systemd adota; senão monta agora
systemctl start mnt-pve-configs.mount mnt-pve-configs-{lxc101,lxc102,lxc103,lxc104,lxc105,lxc107,lxc108,lxc200,vm106}.mount || true
systemctl enable --now samba-configs-check.timer
findmnt -R /mnt/pve/configs -o TARGET,SOURCE,PROPAGATION
