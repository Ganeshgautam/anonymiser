#!/bin/sh
# Run on the Proxmox host. Read-only; inspect output before provisioning.
set -eu
pveversion
lscpu
free -h
pvesm status
df -hT
lsblk
lvs -o lv_name,vg_name,lv_size,data_percent,metadata_percent
qm list
pct list
ip -br addr
ip route
pveam list local
pvesh get /cluster/nextid
uptime
