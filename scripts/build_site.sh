#!/usr/bin/env sh
# Build the static website into _site/ (site files + clinic config + locales).
set -e
cd "$(dirname "$0")/.."
rm -rf _site
mkdir -p _site/data/locales
cp -R site/. _site/
cp config/clinic.json _site/data/clinic.json
cp locales/*.json _site/data/locales/
python3 scripts/render_meta.py _site
echo "Built _site/. Preview: python3 -m http.server 8000 -d _site"
