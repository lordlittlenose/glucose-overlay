# Glucose Overlay for Steam Frame

Shows your latest Dexcom glucose reading and trend arrow in the SteamVR menu, and pops up a
**low-glucose warning in front of you, even in a game**.

> **Not a medical device.** This is a convenience display that depends on an unofficial Dexcom
> interface, your network, and SteamVR. Keep your Dexcom app's own alarms switched on.

## Install

Open **Konsole** on the Frame and paste this one line:

```
curl -fsSL https://raw.githubusercontent.com/lordlittlenose/glucose-overlay/main/install.sh | bash
```

It asks for your Dexcom login, sets everything up, and makes the overlay start by itself
whenever SteamVR runs. Nothing outside your home folder is touched and no `sudo` is needed.

Before you start: in the Dexcom app, turn on **Share** and add at least one follower. Use the login of
the person wearing the sensor. Dexcom Stelo is not supported.

**Update:** run the same line again. Your settings are kept.
**Uninstall:** `~/.local/share/glucose-overlay/install.sh --uninstall` (add `--purge` to also delete your settings).

## Turning it off and on

```
glucose-overlay off      # stops it and keeps it off, even after restarts
glucose-overlay on       # starts it again
glucose-overlay status   # shows whether it is running
```

Useful for troubleshooting (for example, to rule it out when something else misbehaves). If the command
isn't found yet, use `~/.local/bin/glucose-overlay` instead, or restart the Frame once.

## Using it

- **Menu panel:** open the SteamVR menu and click the blood-drop icon. It shows the number, a trend
  arrow and how old the reading is. It turns amber when low/high, red when urgent, and grey when the
  reading is old.
- **Buttons on the panel:** point at **TEST ALERT** (left) to preview the low-glucose banner right
  now, and at **ON / OFF** (right) to pause the app. While OFF it makes no Dexcom requests and shows no
  alerts, and the choice is remembered after restarts. This pauses the app but leaves it loaded, so use
  `glucose-overlay off` (below) to stop it completely.
- **Low alert:** when you drop below the low limit, a banner appears in front of you for a few
  seconds and repeats while you stay low. It is amber for low and red for urgent low.
  Try it any time: `~/.local/share/glucose-overlay/venv/bin/python ~/.local/share/glucose-overlay/overlay.py --test-alert`
  (add `urgent` at the end to see the urgent version).

The alert needs the overlay to be running while you play, which it is whenever SteamVR is open. It
shows through SteamVR's compositor. Whether a particular game on the Frame draws under it is
something to test on your own headset with `--test-alert` while a game is running.

## Settings

Your settings live in `~/.config/glucose-overlay/config.json`. After editing, restart with
`systemctl --user restart glucose-overlay.service`. Only your login is needed; everything else is optional.

| setting | meaning | default |
|---|---|---|
| `region` | `us`, `ous` (outside US) or `jp` | `us` |
| `units` | `mgdl` or `mmol` | `mgdl` |
| `alerts_enabled` | turn the in-game alert on or off | `true` |
| `alert_low` | alert when below this | `70` |
| `urgent_low` | red, urgent alert below this | `55` |
| `alert_seconds` | how long the banner stays up | `8` |
| `alert_repeat_low_minutes` | re-alert interval while low | `10` |
| `alert_repeat_urgent_minutes` | re-alert interval while urgent | `5` |
| `alert_distance_meters` / `alert_height_offset_meters` / `alert_width_meters` | where and how big the banner is | `1.3` / `-0.15` / `0.9` |
| `low`, `high`, `urgent_high` | colors in the menu panel | `70`, `180`, `250` |
| `stale_minutes` | readings older than this turn grey and never alert | `10` |
| `poll_seconds` | how often it checks Dexcom in the background | `60` |

## Good to know

- **Alerts are best-effort.** Dexcom readings arrive every ~5 minutes, then travel phone, then Dexcom's
  servers, then this app. An old or missing reading does **not** trigger an alert.
- **Password storage:** your Dexcom password is saved in plain text in the settings file (readable only
  by your user). Because it is a real account password, use a unique one.
- **Dexcom Share is unofficial.** Dexcom can change it without notice.
- **Troubleshooting:** `systemctl --user status glucose-overlay.service`, and the log at
  `~/.local/share/glucose-overlay/overlay.log`.

## For developers

`python3 test_glucose.py` runs the offline tests (Dexcom client with mocked responses, alert logic,
rendering). The installer can install from a local folder with `GLUCOSE_SRC_DIR=/path ./install.sh`.
MIT licensed.
