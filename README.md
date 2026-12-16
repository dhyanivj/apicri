# Free Live Cricket API & Fossil Hybrid Watch Live Score Widget

A FastAPI service that scrapes live cricket scores from ESPNcricinfo's RSS feed, exposes a JSON API, provides a mobile-friendly `/watch` match picker UI, and formats compact two-line scores for **Fossil Hybrid HR / Gen. 6 Hybrid** smartwatches running **Gadgetbridge**.

Live deployment: **https://apicric.onrender.com/**  
Match Picker UI: **https://apicric.onrender.com/watch**

---

## Architecture Overview

Gadgetbridge deliberately has **no internet permission**, so it cannot fetch scores directly. Instead, three pieces work together:

```
┌─────────────────────────┐      GET /api/watch       ┌──────────────────────┐
│  apicri (FastAPI)       │ ◄──────────────────────── │  Automate (Android)  │
│  Render.com             │    returns gadgetbridge_  │  Polls every 60s     │
│  - /watch (picker UI)   │    json payload           └──────────┬───────────┘
│  - /api/watch/select    │                                      │
└─────────────────────────┘                           Broadcast: Q_PUSH_CONFIG
                                                                 │
                                                                 ▼
┌─────────────────────────┐     Bluetooth LE          ┌──────────────────────┐
│  Fossil Gen. 6 Hybrid   │ ◄──────────────────────── │  Gadgetbridge        │
│  widgetCustom0 on dial  │   pushes upper_text &     │  (Local, offline)    │
└─────────────────────────┘   lower_text to watchface └──────────────────────┘
```

1. **Web Match Picker (`/watch`)**: Open `https://apicric.onrender.com/watch` in any browser to search live matches and pin one to your watch (or choose **Auto** to always show the top live match).
2. **Watch API (`/api/watch`)**: Returns compact team/score strings (e.g., `KARN` / `BENG 273/4*`) plus a pre-built `gadgetbridge_json` string ready for Gadgetbridge's intent API.
3. **Automate Flow (on Android)**: Polls `/api/watch` every 60 seconds and sends an Android broadcast intent (`Q_PUSH_CONFIG`) to Gadgetbridge.
4. **Gadgetbridge + Watch**: Receives `Q_PUSH_CONFIG` and updates `widgetCustom0` on the active E-Ink watchface over Bluetooth LE.

---

## API Endpoints

| Method | Path | Description |
| :--- | :--- | :--- |
| `GET` | `/` | Health check and endpoint index |
| `GET` | `/api/scores` | All live matches (`?team=` for case-insensitive team filter). Cached for `20s` (`CACHE_TTL`). |
| `GET` | `/api/scores/{match_id}` | Single match details by `match_id` |
| `GET` | `/watch` | Dark, mobile-friendly web UI to preview and pin a match |
| `GET` | `/api/watch` | Currently pinned (or top) match formatted for Gadgetbridge `widgetCustom0` (`?match_id=` optional override) |
| `POST` | `/api/watch/select` | Pin a match (`{"match_id": "1546831"}` or `""` for Auto) |

### Example `/api/watch` Response

```json
{
  "source": "live",
  "selected_match_id": "1546831",
  "active_match_id": "1546831",
  "raw_title": "Karnataka v Bengal 273/4 *",
  "upper_text": "KARN",
  "lower_text": "BENG 273/4*",
  "gadgetbridge_payload": {
    "push": {
      "set": {
        "widgetCustom0._.config.upper_text": "KARN",
        "widgetCustom0._.config.lower_text": "BENG 273/4*"
      }
    }
  },
  "gadgetbridge_json": "{\"push\":{\"set\":{\"widgetCustom0._.config.upper_text\":\"KARN\",\"widgetCustom0._.config.lower_text\":\"BENG 273/4*\"}}}"
}
```

---

## Watch & Gadgetbridge Setup

1. **Pair your Fossil Hybrid HR / Gen. 6 Hybrid** with **Gadgetbridge** (requires extracting your watch's `0x...` auth key from Fossil's server; keep the official Fossil app disabled/stopped so it does not compete over Bluetooth).
2. **Create a Watchface with a Custom Widget**:
   - In Gadgetbridge, open **App Manager → `+` (Create watchface)**.
   - Tap **Add widget → Type → Custom widget**.
   - Recommended settings:
     - **Position**: `X = 120`, `Y = 58` (top-center, 12 o'clock)
     - **Width**: `160` (wide enough for `TEAM 123/4*` without clipping)
     - **Update timeout in minutes**: `60`
   - Save and **Activate** the watchface on the watch.
3. **Widget ID**: The first custom widget on the watchface is `widgetCustom0` (a second one would be `widgetCustom1`, etc.).

---

## Automate Setup (Android Background Poller)

On your Android phone (using **Automate** by LlamaLab), build a 4-block loop:

1. **Flow beginning** → connect `GO` to `IN` of **HTTP request**.
2. **HTTP request**:
   - **Request URL**: `https://apicric.onrender.com/api/watch`
   - **Save response**: `Save to variable as text`
   - **Response content or filename**: `resp`
   - Connect `OK` to `IN` of **Broadcast send**.
3. **Broadcast send**:
   - **Package** (`fx` mode): `"nodomain.freeyourgadget.gadgetbridge"`
   - **Action** (`fx` mode): `"nodomain.freeyourgadget.gadgetbridge.Q_PUSH_CONFIG"`
   - **Extras** (`fx` mode):
     ```
     {"EXTRA_CONFIG_JSON": jsonDecode(resp)["gadgetbridge_json"]}
     ```
   - Connect `OK` to `IN` of **Delay**.
4. **Delay**:
   - **Duration** (`fx` mode): `60` (seconds)
   - Connect `OK` back to `IN` of **HTTP request**.

### Android Permissions & Reliability
- Grant Automate's requested privileges (**notifications**, **ignore battery optimizations**, **ignore app hibernation**).
- Add both **Automate** and **Gadgetbridge** to Android's battery-optimization whitelist so background updates keep running when the screen is off.

### Alternative: Termux One-Liner (No Automate)

```bash
while true; do
  JSON=$(curl -s https://apicric.onrender.com/api/watch | jq -r .gadgetbridge_json)
  [ -n "$JSON" ] && /system/bin/am broadcast \
    -a nodomain.freeyourgadget.gadgetbridge.Q_PUSH_CONFIG \
    -p nodomain.freeyourgadget.gadgetbridge \
    --es EXTRA_CONFIG_JSON "$JSON"
  sleep 60
done
```

### Quick Test Over ADB (From Mac/PC)

```bash
adb shell am broadcast \
  -a nodomain.freeyourgadget.gadgetbridge.Q_PUSH_CONFIG \
  -p nodomain.freeyourgadget.gadgetbridge \
  --es EXTRA_CONFIG_JSON '{"push":{"set":{"widgetCustom0._.config.upper_text":"IND 245/4*","widgetCustom0._.config.lower_text":"AUS 210/8"}}}'
```

---

## How to Customize or Change Things

- **Change update interval**:
  - In Automate, edit the **Delay** block (e.g., `30` for 30s or `120` for 2m).
  - In `main.py`, adjust `CACHE_TTL = 20` if you want fresher upstream RSS polling.
- **Change team abbreviations or text length**:
  - Edit `COMMON_TEAM_ABBR` and `_abbreviate_team_score(..., max_len=13)` in `main.py`.
  - If you widen the Custom widget in Gadgetbridge (e.g., `180`–`200`), you can bump `max_len` to `15`–`16`.
- **Use a different custom widget slot**:
  - Update `widgetCustom0` in `_build_watch_response()` inside `main.py` (e.g., `widgetCustom1`).
- **Persistence note on Render**:
  - `selected_match.json` is stored on Render's ephemeral filesystem, so if Render spins down/restarts the container, the pinned match resets to **Auto** (top live match) until you pick one again on `/watch`.

---

## Local Development

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn main:app --reload
```

Then open `http://127.0.0.1:8000/watch` or `http://127.0.0.1:8000/api/watch`.
