# mirrordash-openinghours

**Opening Hours**: a [MirrorDash](https://github.com/Menturan/MirrorDash) module that shows whether shops and
places are open right now, and when they close or open. A port of
[MMM-OpeningHours](https://github.com/Menturan/MMM-OpeningHours) by Menturan and contributors.

![Five places on a Tuesday evening, in the mirror's grey: one line each](screenshot.png)

The hours come from three sources, which you can mix:

- **Google Places (New):** needs an API key and billing. See [Google](#google).
- **OpenStreetMap:** free, no key. Give the element's id, e.g. `node/123456`: search for the place on
  openstreetmap.org, right-click it, pick *Query features* and open the place; the id is the end of its address.
- **Your own hours**, typed into the settings in OpenStreetMap's syntax: `Mo-Fr 07:00-18:00; Sa 08:00-14:00`,
  `Tu,Th 16:00-19:00`, `24/7`. No network at all.

One line per place: a dot, the name, and when that changes on the right: *Stänger 22:00*, *Öppnar imorgon
07:00*, *Öppnar tors 16:00*, or with *Time Left* on, *Stänger om 3 timmar*. Open places are lit and closed ones
dimmed, so the list reads from across the room. Places in another time zone show their own
local times (Google gives the zone). Google's hours include holidays for the coming week.

## Looks

**Mirror grey** (the default): a white dot for open, a grey one for closing soon and a ring for closed.
**Colour**: the original's green, orange and red, on the dot.

## Settings

| Setting | Default | |
|---|---|---|
| Places | none | Each with its source, its Google Place ID, OpenStreetMap id or hours, and a name of your own |
| Google API Key | | Only for Google places |
| Look | Mirror grey | Mirror grey or Colour |
| Time Left | off | *Stänger om 3 timmar* instead of *Stänger 22:00* |
| Today's Hours | off | A line with all of today's hours |
| The Week | off | Today and the next six days, a line each |
| Closing Soon | 30 min | When Open is marked as closing soon; 0 turns it off |
| Hide Closed Places | off | Only places open right now |
| Open Places First | off | Open, then closed, then without hours |
| Text Size | small | |

Under *Advanced*: how often the hours are fetched (every 24 hours) and the legacy Places API, for a Cloud
project that already has it.

OpenStreetMap's holiday rules (`PH`, `SH`) are skipped, so normal hours show on holidays. Hours with months,
dates, week numbers or sunrise show *N/A*, and the log says which part it didn't understand.

## Google

You need a Google Cloud API key with **Places API (New)** enabled. New Cloud projects can no longer enable the
legacy Places API.

1. In the [Google Cloud console](https://console.cloud.google.com/), create or pick a project and set up
   billing: the Places API needs it even within the free usage.
2. Enable [Places API (New)](https://console.cloud.google.com/apis/library/places.googleapis.com).
3. Create a key under *APIs & Services → Credentials*, and restrict it to Places API (New). The mirror calls
   Google itself, so leave *Application restrictions* at *None*.
4. Find each place's ID with the
   [Place ID Finder](https://developers.google.com/maps/documentation/javascript/examples/places-placeid-finder):
   search for the place; clicking it on the map won't do.

**Opening hours are a billed field. The module's authors are not responsible for any charges.** Each place is
one *Place Details Enterprise* request per fetch, once a day by default: 5 places is about 150 requests a month.
The mirror keeps each answer, so a restart or a changed setting doesn't fetch again. A failed fetch keeps the
last known hours and is tried again after 1, 5 and then every 30 minutes, each try billed like any request: a
key that never works costs about 48 requests per place a day. A
[quota](https://console.cloud.google.com/apis/api/places.googleapis.com/quotas) is a cheap safety net.

## From MagicMirror

`places: [["ChIJ…", "ICA"]]` becomes a Google place with the ID and the name; `{ osm: "node/1" }` an
OpenStreetMap place; `{ name, hours }` your own hours. `styling` became separate settings; the layout is new, one line per place, and `textAlign` is gone. Own hours given as
Google-style `periods` and `utcOffsetMinutes` on a place are not carried over.

## Licence

GPL-3.0, as MMM-OpeningHours.

## Development

```bash
uv run --group dev pytest
uvx mirrordash-sdk validate
```
