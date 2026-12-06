#!/usr/bin/env bash
# One-time setup for real driving-distance routing (OSRM).
#
# Downloads a Florida OpenStreetMap extract and preprocesses it into the
# format OSRM's routing server needs. Takes a few minutes. The prepared
# data in osrm-data/ takes about 3.6 GB (including the ~660MB download,
# which is kept), and preprocessing needs extra temporary disk space and
# memory on top of that. Only needs to be run once (the output is reused
# every time `docker compose up` starts the osrm service afterward).
#
# Not required for the rest of the app to work -- routing.py falls back
# to straight-line distance automatically if this hasn't been run yet.
set -euo pipefail

# On Git Bash (Windows), MSYS rewrites any argument that looks like an
# absolute POSIX path into a Windows path before handing it to docker.exe
# -- including paths meant for *inside* the container, and volume-mount
# specs whose host side contains a space (e.g. "OneDrive\Desktop\Keel
# Farms"), which got silently corrupted and broke both osrm-extract's
# --profile argument and the bind mount itself. Disabling that rewriting
# here is the standard fix; it's harmless on real Linux/macOS bash where
# this variable does nothing. If you still hit path errors on Windows,
# run the three `docker run` lines below from PowerShell instead.
export MSYS_NO_PATHCONV=1

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="$SCRIPT_DIR/../osrm-data"
mkdir -p "$DATA_DIR"
cd "$DATA_DIR"

if [ ! -f florida-latest.osm.pbf ]; then
  echo "Downloading Florida OSM extract (one-time, ~625MB)..."
  curl -L -o florida-latest.osm.pbf https://download.geofabrik.de/north-america/us/florida-latest.osm.pbf
fi

if [ -f florida-latest.osrm ]; then
  echo "Already prepared (florida-latest.osrm exists). Delete osrm-data/ to redo this."
  exit 0
fi

echo "Extracting road network (this can take several minutes)..."
docker run --rm -v "$(pwd):/data" osrm/osrm-backend osrm-extract -p /opt/car.lua /data/florida-latest.osm.pbf

echo "Partitioning..."
docker run --rm -v "$(pwd):/data" osrm/osrm-backend osrm-partition /data/florida-latest.osrm

echo "Customizing..."
docker run --rm -v "$(pwd):/data" osrm/osrm-backend osrm-customize /data/florida-latest.osrm

echo "Done. Run 'docker compose up -d osrm' (or restart the full stack) to start serving real routes."
