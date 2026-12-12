#!/usr/bin/env bash
# SOVRA — détection matérielle (CPU / RAM / GPU NVIDIA ou AMD / runtime conteneur)
# Sortie : JSON sur stdout. Aucune dépendance hors coreutils.
# Simulation possible pour les tests :  SOVRA_HW_FAKE=gpu|cpu|amd
set -euo pipefail

json_escape() { printf '%s' "$1" | sed 's/\\/\\\\/g; s/"/\\"/g'; }

if [[ "${SOVRA_HW_FAKE:-}" == "gpu" ]]; then
  cat <<'EOF'
{"arch":"x86_64","os_id":"ubuntu","os_version":"24.04","cpu_model":"Simulated Xeon","cpu_cores":64,
 "ram_gb":512,"avx2":true,"avx512":true,"disk_free_gb":2000,
 "gpu_vendor":"nvidia","gpu_count":2,"gpu_names":"NVIDIA H100 80GB HBM3","vram_total_gb":160,
 "vram_min_gb":80,"compute_cap":"9.0","nvidia_runtime":true}
EOF
  exit 0
elif [[ "${SOVRA_HW_FAKE:-}" == "amd" ]]; then
  cat <<'EOF'
{"arch":"x86_64","os_id":"ubuntu","os_version":"24.04","cpu_model":"Simulated EPYC","cpu_cores":96,
 "ram_gb":1024,"avx2":true,"avx512":true,"disk_free_gb":4000,
 "gpu_vendor":"amd","gpu_count":2,"gpu_names":"AMD Instinct MI300X","vram_total_gb":384,
 "vram_min_gb":192,"compute_cap":"gfx942","nvidia_runtime":false,"amd_devices":true,"amd_gids":"44,110"}
EOF
  exit 0
elif [[ "${SOVRA_HW_FAKE:-}" == "cpu" ]]; then
  cat <<'EOF'
{"arch":"x86_64","os_id":"rhel","os_version":"9.4","cpu_model":"Simulated EPYC","cpu_cores":32,
 "ram_gb":128,"avx2":true,"avx512":true,"disk_free_gb":800,
 "gpu_vendor":"none","gpu_count":0,"gpu_names":"","vram_total_gb":0,
 "vram_min_gb":0,"compute_cap":"","nvidia_runtime":false}
EOF
  exit 0
fi

arch="$(uname -m)"
os_id="unknown"; os_version="unknown"
if [[ -r /etc/os-release ]]; then
  # shellcheck disable=SC1091
  . /etc/os-release
  os_id="${ID:-unknown}"; os_version="${VERSION_ID:-unknown}"
fi

cpu_model="$(awk -F': ' '/model name/{print $2; exit}' /proc/cpuinfo 2>/dev/null || echo unknown)"
cpu_cores="$(nproc 2>/dev/null || echo 1)"
ram_gb="$(awk '/MemTotal/{printf "%d", $2/1024/1024}' /proc/meminfo 2>/dev/null || echo 0)"
grep -qw avx2 /proc/cpuinfo 2>/dev/null && avx2=true || avx2=false
grep -qw avx512f /proc/cpuinfo 2>/dev/null && avx512=true || avx512=false
disk_free_gb="$(df -BG --output=avail /var/lib 2>/dev/null | tail -1 | tr -dc '0-9' || echo 0)"
[[ -z "$disk_free_gb" ]] && disk_free_gb=0

gpu_vendor="none"; gpu_count=0; gpu_names=""; vram_total_gb=0; vram_min_gb=0; compute_cap=""
if command -v nvidia-smi >/dev/null 2>&1 && nvidia-smi -L >/dev/null 2>&1; then
  gpu_vendor="nvidia"
  gpu_count="$(nvidia-smi -L | wc -l | tr -d ' ')"
  gpu_names="$(nvidia-smi --query-gpu=name --format=csv,noheader | sort -u | paste -sd'|' -)"
  mapfile -t mems < <(nvidia-smi --query-gpu=memory.total --format=csv,noheader,nounits)
  total=0; min=999999
  for m in "${mems[@]}"; do
    m="${m// /}"; total=$((total + m)); (( m < min )) && min=$m
  done
  vram_total_gb=$((total / 1024)); vram_min_gb=$((min / 1024))
  compute_cap="$(nvidia-smi --query-gpu=compute_cap --format=csv,noheader 2>/dev/null | head -1 | tr -d ' ' || true)"
elif [[ -d /sys/module/amdgpu ]] && [[ -e /dev/kfd ]]; then
  # GPU AMD (ROCm) : inventaire par sysfs (sans outil ROCm) ; architecture gfx via rocminfo si présent
  gpu_vendor="amd"; total=0; min=0
  for d in /sys/class/drm/card*/device; do
    [[ "$(cat "$d/vendor" 2>/dev/null)" == "0x1002" && -r "$d/mem_info_vram_total" ]] || continue
    b="$(cat "$d/mem_info_vram_total")"; g=$((b / 1024 / 1024 / 1024))
    (( g < 4 )) && continue   # carte graphique intégrée : ignorée
    gpu_count=$((gpu_count + 1)); total=$((total + g)); (( min == 0 || g < min )) && min=$g
    n="$(cat "$d/product_name" 2>/dev/null || true)"; [[ -n "$n" && "$gpu_names" != *"$n"* ]] && gpu_names="${gpu_names:+$gpu_names|}$n"
  done
  vram_total_gb=$total; vram_min_gb=$min; [[ -z "$gpu_names" ]] && gpu_names="AMD GPU"
  compute_cap="$(rocminfo 2>/dev/null | grep -m1 -oE 'gfx[0-9a-f]+' || true)"
fi
# Accès des conteneurs aux GPU AMD : /dev/kfd et /dev/dri/renderD*, groupes propriétaires (identifiants numériques)
amd_devices=false; amd_gids=""
if [[ "$gpu_vendor" == "amd" && -e /dev/kfd ]] && compgen -G "/dev/dri/renderD*" >/dev/null; then
  amd_devices=true
  amd_gids="$(stat -c %g /dev/kfd /dev/dri/renderD* 2>/dev/null | sort -un | paste -sd, -)"
fi

nvidia_runtime=false
if command -v docker >/dev/null 2>&1; then
  docker info --format '{{json .Runtimes}}' 2>/dev/null | grep -q nvidia && nvidia_runtime=true
  command -v nvidia-ctk >/dev/null 2>&1 && nvidia_runtime=true
fi

cat <<EOF
{"arch":"$(json_escape "$arch")","os_id":"$(json_escape "$os_id")","os_version":"$(json_escape "$os_version")",
 "cpu_model":"$(json_escape "$cpu_model")","cpu_cores":${cpu_cores},"ram_gb":${ram_gb},
 "avx2":${avx2},"avx512":${avx512},"disk_free_gb":${disk_free_gb},
 "gpu_vendor":"${gpu_vendor}","gpu_count":${gpu_count},"gpu_names":"$(json_escape "$gpu_names")",
 "vram_total_gb":${vram_total_gb},"vram_min_gb":${vram_min_gb},"compute_cap":"$(json_escape "$compute_cap")",
 "nvidia_runtime":${nvidia_runtime},"amd_devices":${amd_devices},"amd_gids":"${amd_gids}"}
EOF
