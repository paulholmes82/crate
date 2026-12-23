#!/bin/zsh
# Writes the Mac's memory, swap and LaCie state to a JSON file for Crate's status card. Crate runs inside OrbStack's
# Linux VM, so it can't see these itself. Run every minute by com.paulholmes.crate-host-stats (see host/README.md).
# Only reads: sysctl, memory_pressure, top, df and docker stats. Anything that could hang (a stuck drive, a hung
# OrbStack) has a time limit, and a missing value is left out rather than stopping the rest.
export PATH="/usr/local/bin:/opt/homebrew/bin:$HOME/.orbstack/bin:/usr/bin:/bin:/usr/sbin:/sbin"
OUT="${1:-$HOME/docker/crate/data/host-stats.json}"
limit() { perl -e 'alarm shift; exec @ARGV' "$@"; }   # macOS has no timeout(1)

mem_gb=$(( $(sysctl -n hw.memsize) / 1073741824 ))
case "$(sysctl -n kern.memorystatus_vm_pressure_level 2>/dev/null)" in
  1) pressure=normal ;; 2) pressure=warn ;; 4) pressure=critical ;; *) pressure=unknown ;;
esac
free_pct=$(memory_pressure -Q 2>/dev/null | awk -F': ' '/free percentage/ {gsub(/%/, "", $2); print $2+0}')
read swap_total swap_used <<< "$(sysctl -n vm.swapusage | awk '{for (i=1;i<=NF;i++) {if ($i=="total") t=$(i+2); if ($i=="used") u=$(i+2)}; gsub(/M/,"",t); gsub(/M/,"",u); printf "%d %d", t, u}')"

# Memory per app as top counts it (compressed and swapped pages included, like the OrbStack watchdog), in MB.
rows=$(limit 20 top -l 1 -stats command,mem 2>/dev/null | awk '
  /^COMMAND/ {on=1; next}
  on && NF >= 2 {
    v=$NF; sub(/[+-]$/, "", v); n=v+0
    if (v ~ /G$/) n*=1024; else if (v ~ /K$/) n/=1024; else if (v !~ /M$/) n/=1048576
    $NF=""; sub(/ +$/, ""); printf "%d\t%s\n", n, $0 }')
orb_mb=$(print -r -- "$rows" | awk -F'\t' '$2 ~ /^OrbStack/ {t+=$1} END {printf "%d", t}')
plex_mb=$(print -r -- "$rows" | awk -F'\t' '$2 ~ /^Plex/ {t+=$1} END {printf "%d", t}')
# The biggest apps, each app's helper processes added together (top cuts names to 16 characters).
top=$(print -r -- "$rows" | awk -F'\t' '{n=$2
  if (n ~ /^OrbStack/) n="OrbStack"; else if (n ~ /^Google Chrome/) n="Chrome"; else if (n ~ /^Claude/) n="Claude"
  else if (n ~ /^com\.apple\.WebKit/) n="Safari (web pages)"; else if (n ~ /^Plex/) n="Plex"; t[n]+=$1} END {for (n in t) printf "%d\t%s\n", t[n], n}' \
  | sort -rn | head -6 | awk -F'\t' '{gsub(/\\/, "\\\\", $2); gsub(/"/, "\\\"", $2); printf "%s{\"name\":\"%s\",\"mb\":%d}", (NR>1?",":""), $2, $1}')

containers=$(limit 15 docker stats --no-stream --format '{{.Name}}\t{{.MemUsage}}' crate slskd 2>/dev/null | awk -F'\t' '{
  split($2, a, " / "); v=a[1]; n=v+0
  if (v ~ /GiB$/) n*=1024; else if (v ~ /KiB$/) n/=1024; else if (v ~ /[0-9]B$/) n/=1048576
  printf "%s\"%s\":%d", (NR>1?",":""), $1, n }')

if [ -d /Volumes/LaCie/Music ] && df_line=$(limit 10 df -k /Volumes/LaCie 2>/dev/null | tail -1); then
  lacie=$(print -r -- "$df_line" | awk '{printf "{\"mounted\":true,\"total_gb\":%d,\"free_gb\":%d}", $2/1048576, $4/1048576}')
else
  lacie='{"mounted":false}'
fi

tmp="$OUT.tmp"
print -r -- "{\"at\":$(date +%s),\"memory_gb\":$mem_gb,\"pressure\":\"$pressure\",\"free_pct\":${free_pct:-null},\
\"swap_used_mb\":${swap_used:-null},\"swap_total_mb\":${swap_total:-null},\"orbstack_mb\":${orb_mb:-null},\
\"plex_mb\":${plex_mb:-null},\"top\":[$top],\"containers\":{$containers},\"lacie\":$lacie}" > "$tmp" && mv "$tmp" "$OUT"
