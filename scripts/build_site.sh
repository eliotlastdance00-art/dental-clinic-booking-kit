#!/usr/bin/env sh
# Build the static website into _site/ (site files + resolved doctor config + locales).
set -e
cd "$(dirname "$0")/.."
rm -rf _site
mkdir -p _site/data/locales
cp -R site/. _site/
# the config is resolved against its specialty preset, so the site gets the full list of services and texts
python3 -c "import json, sys; sys.path.insert(0, '.'); from bot.config import load_clinic, public_clinic; \
json.dump(public_clinic(load_clinic()), open('_site/data/clinic.json', 'w', encoding='utf-8'), ensure_ascii=False)"
cp locales/*.json _site/data/locales/
# render the default language to HTML (needs Node 18+), inline CSS and data
node scripts/prerender.mjs _site
echo "Built _site/. Preview: python3 -m http.server 8000 -d _site"
