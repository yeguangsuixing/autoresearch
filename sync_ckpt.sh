#!/usr/bin/env bash
while true; do
  for d in /home/orbit/orbit/p5/g*/exp-*; do
    [ -d "$d" ] || continue
    n=$(basename "$d")
    g=$(basename "$(dirname "$d")")
    dst="/home/orbit/orbit_test/p5/$g/$n"
    mkdir -p "$dst"
    cp -f "$d"/epoch-*.pt "$dst"/ 2>/dev/null || true
  done
  sleep 1
done
