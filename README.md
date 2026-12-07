# snow-watch

snow-watch scores powder days for one rider. A small script runs on that rider's machine, reads a profile, and prints JSON. The Grok Bot only turns that JSON into words.

The script decides. The bot talks.

## What it does

Each run looks at the mountains in a rider profile. It scores four alert types:

- **Week-out outlook.** A day far enough out that the rider can still book travel.
- **48 h storm.** Fresh snow in the next two days, checked against that rider's lines.
- **Bluebird.** A clear day after a cold storm.
- **Fizzle.** A heads-up that was sent earlier and has fallen apart.

The same alert is not sent twice. A change of 3 inches or more sends an update. Quiet hours hold the JSON until the window opens. The bot should stay quiet unless `deliver` is true.

Backcountry alerts are weather only. They include the regional avalanche center link. They never say go or no-go.

## Why this is more accurate than one source

One forecast can miss the timing or the amount on a mountain. snow-watch reads OpenSnow when the rider supplies it, plus Open-Meteo and the National Weather Service when that office covers the hill.

The alert total is the bias-corrected weighted blend. Each source total minus its learned bias is multiplied by that source's weight, and those weights are scaled to sum to 1. With no saved calibration the bias is 0 and the weights are equal, so the blend is the mean of the source totals. The raw median stays in the consensus block as `median` and does not fire an alert. When the sources sit close together, confidence is high. When they split, confidence drops and the JSON says so. A line looks like this: `OpenSnow 14 in, models 6 to 9 in, low confidence`.

Each alert also has a consensus block with `low`, `high`, `confidence`, and one row per source. The row has the raw total, the bias-corrected total, and the weight used in that blend. OpenSnow rows are marked `shareable: false`. They stay in the local JSON so the bot can mention them. They are left out of every export.

Personal lines matter too. A park rider and a groomer rider do not share one threshold. Style presets set the starting lines. The rider can override any of them.

## How a run fits together

```
rider.yaml
    |
    v
snow-watch check ---- opensnow.json     rider's own access
    |                 Open-Meteo         elevation, cached, no key
    |                 api.weather.gov    US grids, cached, no key
    v
alert.json  -->  Grok Bot says it in plain words
    |
 state.json       so the same alert is not sent twice
 verify.jsonl     local forecast checks and taps, never uploaded
```

## Quickstart

```bash
pip install -e ".[dev]"
snow-watch check \
  --profile examples/riders/park_snowboarder.yaml \
  --state state.json \
  --opensnow examples/opensnow.json \
  --dry-run \
  --now 2026-12-07T12:00:00-07:00
```

`--dry-run` uses a built-in storm and does not write `state.json`. It does not call the network. Drop `--dry-run` and `--now` to score live forecasts. The cache lives in `~/.cache/snow-watch`.

Sample riders:

- `examples/riders/park_snowboarder.yaml`
- `examples/riders/backcountry_skier.yaml`
- `examples/riders/groomer_cruiser.yaml`

## Profile

```yaml
name: Park sample
sport: snowboard          # ski or snowboard
styles: [park]            # groomers, park, trees, steeps, backcountry, powder
ability: intermediate     # beginner, intermediate, advanced, expert
units: imperial           # imperial or metric
timezone: America/Denver  # quiet hours use this zone
has_opensnow: true
quiet_hours:
  start: "21:00"
  end: "07:00"
alert_windows:
  week_out_min_days: 4
  week_out_max_days: 10
  storm_hours: 48
mountains:
  - name: Brighton        # name or catalog id
    travel:
      mode: drive         # drive or fly
      lead_time_hours: 2
    # optional, in the rider's units
    # thresholds:
    #   min_new_snow: 5
```

Threshold numbers use the rider's units. Imperial is inches, Fahrenheit, and mph. Metric is centimeters, Celsius, and km/h. The snow-to-liquid ratio is just a number.

Style starting points, before ability adjusts them:

| Style | Storm snow | Max wind | Wind can block the alert |
| --- | --- | --- | --- |
| groomers | 3 in | 30 mph | yes |
| park | 6 in | 25 mph | yes |
| trees | 8 in | 45 mph | no |
| steeps | 8 in | 35 mph | no |
| powder | 8 in | 35 mph | no |
| backcountry | 10 in | 40 mph | no, weather only |

Beginner lowers the snow line a bit and allows less wind. Expert raises both. The exact factors are in `snow_watch/thresholds.py`.

If several styles are set, the lowest snow line is used, and the strictest wind and temperature lines are used. Any backcountry style makes every alert weather only.

A week-out day starts at day 4, or later when the lead time is longer. It does not start inside the first two days. Those belong to the 48 h storm. A flyer can still get a 48 h alert. `enough_lead_time` is false, and the reason list says the storm is short notice.

Override keys: `min_new_snow`, `week_out_min_snow`, `bluebird_min_snow`, `min_slr`, `max_temp`, `max_wind`, `max_cloud_pct`.

## Learning

Learning stays on the rider's machine. Nothing in this repo uploads a log.

`snow-watch resolve --profile rider.yaml` writes a `learning` block and a `tuning` block. Each tuning value records `offset_in` and `origin`: `preset`, `learned`, or `rider-set`. A mountain override is `rider-set`. Running resolve again does not change the file.

The rider's bot can append a verification log. A `forecast_check` row is one source total against the snow that fell. Use SNOTEL when the catalog station is `valid`. Otherwise the rider reports the total. A `useful` row is the "was this useful?" tap on an alert. A `morning` row is the "how was it?" tap the next morning, with rating `great`, `ok`, or `poor`.

```bash
snow-watch learn --profile rider.yaml --log verify.jsonl --dry-run
snow-watch explain --profile rider.yaml --log verify.jsonl
snow-watch undo-last-tuning --profile rider.yaml
```

`--dry-run` prints the nudge and does not write the profile. `explain` prints the rules and the current calibration and does not write either.

Bias is the mean of forecast minus observed snow for one mountain, one source, and one 24 hour lead bucket, using the last 20 checks. Fewer than 3 checks leaves the bias at 0. The bias is capped at 6 inches either way.

A source weight is 1 divided by the mean absolute residual of its last 20 checks plus 0.5 inch. The residual is forecast minus observed minus that bucket's bias. Fewer than 3 checks leaves the source unlearned, and an unlearned source keeps a raw weight of 1. At score time the weights of the sources in that blend are scaled so they sum to 1.

A snow-line nudge moves storm, week-out, and bluebird minimums by 0.5 inch, and only if the last nudge was at least 7 days ago. Three or more "not useful" or "poor" taps, and more of those than positive taps, raise the lines. Three or more positive taps, and more of those than negative taps, lower the lines. The offset stays within 2 inches of the preset. Rider-set thresholds are left alone. The change is written into the profile with a sentence, and undo-last-tuning puts the old offsets back.

Positive taps are `useful: true` or a morning rating of `great`. Negative taps are `useful: false` or `poor`. `ok` does not vote. Pass `--calibration` on `check` to apply a saved calibration file. OpenSnow rows can teach the local bias. They are marked `shareable: false` and `export_calibration` drops them.

## How the Grok Bot uses the JSON

Read the object. Do not score the weather again.

- Speak only when `deliver` is true.
- If `reason` is `quiet_hours`, say nothing. Run again at `hold_until`.
- If `reason` is `nothing_due`, say nothing.
- For each alert, use `type`, `confidence`, `why`, and `consensus.note`.
- If `safety` is present, say the statement and give the link. Do not add a go or no-go.

`why` is a list of short facts. The bot can phrase them. It should not change the decision.

A shortened dry-run alert for the park sample looks like this. The command above prints the full object. Times are ISO. Snow is in the rider's units.

```json
{
  "deliver": true,
  "reason": "alert",
  "alerts": [
    {
      "id": "brighton|storm_48h|2026-12-09",
      "type": "storm_48h",
      "mountain_name": "Brighton",
      "due": true,
      "confidence": "high",
      "confidence_score": 0.85,
      "enough_lead_time": true,
      "consensus": {
        "agree": true,
        "snow": 14.4,
        "snow_unit": "in",
        "note": "OpenSnow 14 in, models 14.4 in"
      },
      "why": [
        "48 h new snow consensus 14.4 in (threshold 6 in)",
        "OpenSnow 14 in, models 14.4 in",
        "snow-to-liquid ratio 15 to 1",
        "snow level stays below the base",
        "Wednesday, weekday"
      ],
      "safety": null
    }
  ]
}
```

Alert types in `type` are `week_out`, `storm_48h`, `bluebird`, and `fizzle`.

## OpenSnow input

The script does not log in, scrape, or store OpenSnow credentials. The bot passes a file the rider already has, such as a forwarded Daily Snow email or JSON the bot normalized from a page the rider can see.

`--opensnow` accepts two shapes.

JSON:

```json
{
  "captured_at": "2026-12-07T12:00:00-07:00",
  "locations": [
    {
      "slug": "brighton",
      "name": "Brighton",
      "periods": [
        {
          "start": "2026-12-07T18:00:00-07:00",
          "end": "2026-12-08T18:00:00-07:00",
          "snow_in": 14,
          "snow_level_ft": 7000
        }
      ]
    }
  ]
}
```

Numbers older than 24 hours are ignored. A file that contains a password, cookie, or token is rejected.

Email text is parsed when the file is not JSON. A resort line looks like `Brighton: 8-12"`. The fixtures in this repo are original. Do not commit real OpenSnow text.

Multi-day OpenSnow totals (days 1 to 5, days 6 to 10) are context on a week-out alert. They do not fire an alert by themselves, because they do not say which day.

If `has_opensnow` is true and no file is passed, the run uses models only and records that gap.

Every OpenSnow value is tagged `source_id`, `lead_h`, and `shareable: false`. `snow_watch/tags.py` is the export path. It drops those values. The script still does not log in or fetch OpenSnow.

### Reading safety

`snow_watch/data/opensnow_reading.json` is a maintainer switch the bot can read:

```json
{ "opensnow_reading": true }
```

Set it to false and ship that file to turn tier 3 reading off for everyone. The bot may also keep a read log of time, page id, and HTTP status. That log must not store page content.

`judge` in `snow_watch/opensnow_safety.py` returns stop for status 429, a `Retry-After` header, `cf-mitigated: challenge`, status 403, or a captcha or login-wall marker. A stop waits 24 hours. Two stops in 7 days turn reading off until those rows age out.

## Resort catalog

`snow_watch/data/resorts.json` is a North America seed. Each entry has an id, a name, latitude, longitude, base and summit elevation in meters, a timezone, a country, an OpenSnow slug when one is known, an avalanche center link, and a `snotel` block.

`snotel` has `station_id`, `distance_km`, `elevation_diff_m`, and `valid`. `valid` is true when the nearest active NRCS SNOTEL station is within 15 km. `elevation_diff_m` is the station elevation minus the resort base. When none is near, including resorts outside the United States, every field is null. The script does not fetch the station. The verification log uses the rider's own report in that case.

Match a profile mountain by id, name, or alias. Add a resort by copying an entry. Keep `id` unique. The same fields work for a resort outside North America.

Elevations are rounded published figures. Check them before you trust a close call on the snow level.

## Data sources and attribution

Every alert lists the sources that supplied a number. Copy those lines through to the rider.

| Source | Role | Terms |
| --- | --- | --- |
| Open-Meteo | Hourly forecast at mid-mountain elevation. Three models are averaged: GFS, ECMWF IFS, and GEM. | [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Say "Weather data by Open-Meteo.com" and link [open-meteo.com](https://open-meteo.com/). This project averages models and converts units. |
| National Weather Service | US grid forecasts from [api.weather.gov](https://www.weather.gov/). Snowfall, temperature, snow level, precipitation, wind, and sky cover. | US government work, public domain. The client sends a User-Agent that names snow-watch. |
| OpenSnow | Rider-supplied forecast. Primary context for riders who already use it. | Not fetched by this program. Do not redistribute OpenSnow text. [opensnow.com](https://opensnow.com/) |
| SNOTEL | Nearby station id in the catalog, for a local observed-snow check. | Not fetched. NRCS station list and observations are US government work. |
| Avalanche centers | Link only, on backcountry alerts. | Homepages, or [avalanche.org](https://avalanche.org/) when the seed does not pin a zone. No forecast text is stored. |

Open-Meteo asks non-commercial projects to stay inside the free API limits and to cache. snow-watch caches Open-Meteo for 60 minutes and NWS for 30 minutes. A paid product that calls Open-Meteo for customers needs an Open-Meteo subscription. One rider running this on their own machine is the use this repo is built for.

NWS does not cover Canada. Those resorts use Open-Meteo, and OpenSnow when the rider supplies it.

### Catalog license

The seed list is an independent list of public facts: names, approximate coordinates, and published elevations. It is not a copy of OpenSkiMap, OpenSkiData, or OpenStreetMap. The code and this file are MIT.

OpenSkiData is built from OpenStreetMap and Skimap.org. It is under the Open Database License (ODbL). Do not paste an OpenSkiData extract into `resorts.json`. Put any later import in its own file, license that file under the ODbL, and keep this attribution with it:

`Data from OpenSkiData / OpenSkiMap.org, © OpenStreetMap contributors (ODbL), Skimap.org, Who's On First, © Mapterhorn.`

## Safety

Snow and backcountry travel can hurt or kill you. This tool reports weather. It does not rate avalanche danger. It does not tell you to go. Read the avalanche forecast before you leave a gate. Forecasts are wrong sometimes. You decide.

## Tests

```bash
ruff check .
pytest
```

GitHub Actions runs the same two commands on Python 3.12.

## Contributing

Work on a branch and open a pull request. Do not push to `main`. Do not merge your own pull request. Matt reviews and squash-merges. Add new commits to update a branch. Do not force-push.

`ruff check .` and `pytest` must pass.

Do not add secrets. Do not add OpenSnow credentials. Do not commit real OpenSnow forecast text. Do not copy a personal threshold list in as the product default.

Not in v1:

- Live SNOTEL downloads. The catalog names a station. `fetch_snotel` still returns nothing.
- Logging in, scraping, or fetching OpenSnow. The reading guard only judges a status the bot already has.
- A shared upload, a Cloudflare account, or any user account.
- A full ensemble (dozens of members). v1 averages three deterministic Open-Meteo models.
- Avalanche danger ratings.
- A separate alert for the days between 48 hours and the week-out window. Short notice is a flag on the 48 h alert.
- The words the rider hears. That stays in the bot.
