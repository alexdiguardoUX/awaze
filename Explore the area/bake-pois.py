#!/usr/bin/env python3
"""
Pre-bake nearby-POI data for the "Explore the area" prototype.

Queries OpenStreetMap (Overpass API) once for each category around the property
and writes the results to poi-data.js, which index.html loads for instant,
offline-friendly results (no live API call per visitor).

Run monthly (or whenever you want fresh data):

    python3 bake-pois.py

It rewrites poi-data.js in place. Commit/redeploy that file and the demo shows
the refreshed local area. Re-run is safe and idempotent.

NOTE: This mirrors the PROPERTY + CATEGORIES config in index.html. If you change
those there, change them here too (or, in production, generate both from one
shared config).
"""

import json
import sys
import time
import urllib.request
import urllib.error
from datetime import date

# ---- Must match index.html ----
PROPERTY = {"lat": 53.3661, "lng": -1.8166}

CATEGORIES = [
    {"id": "bars", "radius": 6000, "fallback": "Food & drink",
     "osm": [r'amenity~"^(bar|pub|restaurant|cafe|biergarten|fast_food)$"']},
    {"id": "shops", "radius": 6000, "fallback": "Shop",
     "osm": [r'shop~"^(supermarket|convenience|general|grocery|greengrocer|bakery|butcher|deli|farm)$"']},
    {"id": "explore", "radius": 15000, "fallback": "Attraction",
     "osm": [
         r'tourism~"^(attraction|museum|viewpoint|artwork|gallery|theme_park|zoo|picnic_site)$"',
         r'historic~"^(castle|monument|ruins|memorial|archaeological_site)$"',
         r'leisure~"^(park|nature_reserve|garden|sports_centre|golf_course|water_park)$"',
         r'natural=peak',
     ]},
    {"id": "transport", "radius": 25000, "fallback": "Stop",
     "osm": [
         {"sel": r'railway~"^(station|halt)$"', "radius": 25000},
         {"sel": r'aeroway=aerodrome', "radius": 45000},
         {"sel": r'amenity=bus_station', "radius": 15000},
         {"sel": r'highway=bus_stop', "radius": 3000},
     ]},
]

# Fields kept on each place (everything the UI uses)
TRIM = ["cuisine", "opening_hours", "phone", "contact:phone", "website",
        "contact:website", "addr:housenumber", "addr:street", "addr:city", "addr:postcode"]

# Public Overpass mirrors — tried in order if one is busy/rate-limited
ENDPOINTS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
]


def build_query(cat):
    lat, lng = PROPERTY["lat"], PROPERTY["lng"]
    parts = []
    for o in cat["osm"]:
        if isinstance(o, str):
            sel, r = o, cat["radius"]
        else:
            sel, r = o["sel"], o.get("radius", cat["radius"])
        parts.append(f"node[{sel}](around:{r},{lat},{lng});way[{sel}](around:{r},{lat},{lng});")
    return f'[out:json][timeout:25];({"".join(parts)});out center 90;'


def overpass(query):
    last_err = None
    for endpoint in ENDPOINTS:
        for attempt in range(4):
            try:
                req = urllib.request.Request(
                    endpoint, data=query.encode("utf-8"),
                    headers={"Content-Type": "text/plain", "User-Agent": "awaze-explore-bake/1.0"})
                with urllib.request.urlopen(req, timeout=90) as resp:
                    return json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as e:
                last_err = e
                if e.code in (429, 504):           # busy / rate-limited → back off & retry
                    wait = 10 * (attempt + 1)
                    print(f"   {endpoint} -> {e.code}, retrying in {wait}s")
                    time.sleep(wait)
                    continue
                break                               # other HTTP error → next endpoint
            except Exception as e:
                last_err = e
                time.sleep(5)
        print(f"   giving up on {endpoint}")
    raise RuntimeError(f"All Overpass endpoints failed: {last_err}")


def poi_name(tags, cat):
    if tags.get("name"):
        return tags["name"]
    if tags.get("aeroway"):
        return "Airport"
    if tags.get("railway"):
        return "Railway station"
    if tags.get("highway") == "bus_stop" or tags.get("amenity") == "bus_station":
        return "Bus stop"
    return cat["fallback"]


def poi_type(tags):
    t = (tags.get("amenity") or tags.get("shop") or tags.get("tourism") or
         tags.get("leisure") or tags.get("historic") or tags.get("railway") or
         tags.get("aeroway") or ("bus stop" if tags.get("highway") == "bus_stop" else "") or "place")
    return t.replace("_", " ")


def parse(data, cat):
    seen, out = set(), []
    for el in data.get("elements", []):
        if el["type"] == "node":
            lat, lng = el.get("lat"), el.get("lon")
        else:
            c = el.get("center") or {}
            lat, lng = c.get("lat"), c.get("lon")
        if lat is None or lng is None:
            continue
        tags = el.get("tags", {})
        name = poi_name(tags, cat)
        key = f"{name}@{lat:.4f},{lng:.4f}"
        if tags.get("name") and name in seen:
            continue
        if tags.get("name"):
            seen.add(name)
        if key in seen:
            continue
        seen.add(key)
        out.append({
            "lat": round(lat, 6), "lng": round(lng, 6),
            "name": name, "type": poi_type(tags),
            "tags": {k: tags[k] for k in TRIM if k in tags},
        })
    return out


def main():
    result = {}
    for cat in CATEGORIES:
        print(f"Querying '{cat['id']}' ...")
        pois = parse(overpass(build_query(cat)), cat)
        print(f"   {len(pois)} places")
        result[cat["id"]] = pois
        time.sleep(3)  # be polite to the shared API between categories

    payload = (
        "/* Auto-generated by bake-pois.py — do not edit by hand. */\n"
        f"/* Baked: {date.today().isoformat()} for property at "
        f"{PROPERTY['lat']},{PROPERTY['lng']} */\n"
        f"window.POI_DATA = {json.dumps(result, ensure_ascii=False, separators=(',', ':'))};\n"
        f'window.POI_DATA_BAKED_AT = "{date.today().isoformat()}";\n'
    )
    with open("poi-data.js", "w", encoding="utf-8") as f:
        f.write(payload)
    total = sum(len(v) for v in result.values())
    print(f"\nWrote poi-data.js — {total} places across {len(result)} categories.")


if __name__ == "__main__":
    sys.exit(main())
