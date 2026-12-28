# TokPaper

**TokPaper — your homelab and local AI, on any e-reader.**

TokPaper turns an old e-reader or tablet running [KOReader](https://koreader.rocks) into a calm, always-on dashboard for your
homelab and local AI rig: live tokens per second for every LLM engine, GPU load and VRAM, Proxmox guests, service health,
Home Assistant devices and the weather. A small Python server renders the screens as PNG images and a KOReader plugin shows them
full screen, so the device does almost no work and sips battery.

Website: <https://tokpaper.com> · Source: <https://github.com/raman164/tokpaper>

<p align="center">
  <img src="docs/img/kobo-desk-x100v-c.jpg" alt="TokPaper on a Kobo Libra Colour on a desk stand, showing the live overview" width="420">
</p>

<p align="center"><b>Android tablet</b></p>
<p align="center">
  <img src="docs/img/tab-overview.png" alt="Overview screen on an Android tablet" width="260">
  <img src="docs/img/tab-engines.png" alt="LLM engines screen with live tok/s" width="260">
  <img src="docs/img/home.png" alt="Home Assistant screen with tap-to-toggle rows" width="260">
</p>

<p align="center"><b>Kobo Libra Colour (e-ink)</b></p>
<p align="center">
  <img src="docs/img/kobo-colour.png" alt="Overview screen on a Kobo Libra Colour" width="260">
  <img src="docs/img/kobo-gpus.png" alt="GPUs screen on a Kobo Libra Colour" width="260">
  <img src="docs/img/kobo-weather.png" alt="Weather screen on a Kobo Libra Colour" width="260">
</p>

<p align="center"><b>Tablet in landscape</b></p>
<p align="center">
  <img src="docs/img/tab-landscape.png" alt="Overview screen on an Android tablet in landscape" width="800">
</p>

All screenshots use the built-in demo data (`tokpaper serve --demo`).

## What makes it different

- **Live tok/s per LLM engine.** vLLM, llama.cpp, Ollama, Seppia and any OpenAI-compatible server, with model name,
  running/waiting requests, KV cache and prefix-cache hit rate where the engine reports them.
- **GPUs.** VRAM, utilisation, temperature, power and fan for NVIDIA cards, locally or on other hosts through a tiny agent,
  plus host RAM, load and disk.
- **Proxmox.** Nodes, VMs, containers and storage from a read-only API token. Dozens of guests still fit.
- **Service checks.** TCP and HTTP checks with latency, grouped, with the failing ones called out.
- **Home Assistant.** Lights, plugs, switches, power, temperature, doors and locks, grouped by area. Optional **tap to toggle**
  for lights, plugs and switches, with **ask-first** and **display-only** guards for devices you want protected.
- **Weather.** Open-Meteo (no API key): now, next 24 hours, 7-day forecast, sunrise and sunset.
- **E-ink themes and burn-in shift.** `dark` (AMOLED), `paper` (black and white e-ink) and `paper-color` (Kaleido colour).
  Content drifts a few pixels over time to protect screens from burn-in.
- **Auto-discovery.** The plugin finds the server on your Wi-Fi by itself. No typing addresses on an e-reader.
- **Phone setup page with PIN.** Scan your network, tick what to show, type a city, press Save. No TOML editing needed
  (the file still exists for power users).

## Supported devices

TokPaper runs inside KOReader, so any device KOReader supports works:

| Device | Notes |
|---|---|
| Kindle (jailbroken) | black and white, `paper` theme |
| Kobo | black and white, or Kaleido colour (Libra Colour, Clara Colour) with `paper-color` |
| PocketBook | via KOReader |
| Android phones and tablets | `dark` theme, fast refresh |
| iPad, iPhone, any browser | open `/view` (see [Any browser](#any-browser-ipad-iphone-old-laptops)) |

The clock colon blinks only on colour and Android screens. Black and white e-ink would flash and ghost, so it stays steady there.

## Any browser: iPad, iPhone, old laptops

KOReader does not exist on iOS, so the server also serves a tiny web page that turns any browser into a TokPaper display. No install, no app.

1. On the device, open `http://192.0.2.10:8098/view` (use your server's address; `homelab.local` works too if your network resolves it).
2. On iPad or iPhone: Safari, Share, **Add to Home Screen**. It then opens full screen like an app and keeps the screen awake.
3. Tap the right third of the screen for the next screen, the left third for the previous one, the middle for a small menu (theme, fullscreen). Swiping left and right also works, and so do the arrow keys.

On the clock screen the colon blinks, like on Android.

Options go in the address: `?theme=dark|paper|paper-color` (remembered per device) and `?screen=home` to start on a given screen. On the Home screen you can tap a light or plug to toggle it, with the same confirmation rules as on e-readers.

Like the rest of TokPaper, `/view` is for your LAN only. Do not expose it to the internet.

## Quick start

You need one always-on machine on your LAN to run the server (a homelab box, a Raspberry Pi, a NAS).

### Docker Compose (recommended)

```sh
git clone https://github.com/raman164/tokpaper.git
cd tokpaper
mkdir -p config
docker compose up -d
docker compose logs tokpaper     # shows the setup URL and PIN
```

The container listens on port 8098 and uses host networking, because LAN discovery (UDP broadcast on port 48090) does not
cross Docker's bridge. Your configuration lives in `./config/tokpaper.toml` and is created on first save.

### pipx or pip

```sh
pipx install tokpaper            # once published on PyPI
# or from a checkout:
pip install .

tokpaper serve --config ~/.config/tokpaper/tokpaper.toml
```

`python -m tokpaper` works too. Python 3.11 or newer. The only dependency is Pillow.

### Try it with demo data

```sh
tokpaper serve --demo
tokpaper render overview --demo --w 1072 --h 1448 --theme paper --out overview.png
```

`render` needs `--w` and `--h` (the pixel size of your screen). Themes: `dark`, `paper`, `paper-color`.

### CLI

```
tokpaper check-config FILE     validate a config file
tokpaper detect HOST [HOST...] probe the listed hosts, print a suggested config
tokpaper snapshot --config F   print one snapshot as JSON
tokpaper agent                 run the per-host stats agent (GPU, RAM, load, disk)
tokpaper serve                 run the HTTP server (--config FILE | --demo, --host, --port,
                               --no-discovery, --no-setup)
tokpaper render SCREEN         render one PNG (--config FILE | --demo, --w, --h, --theme, --out)
```

## First run: the setup page

When `serve` starts it prints one line like:

```
TokPaper running: http://192.0.2.10:8098/  ·  setup: http://192.0.2.10:8098/setup  ·  setup PIN 123456
```

Open the setup URL on your phone or computer, enter the PIN, then:

1. **Scan** your network (for example `192.0.2.0/24` or `192.0.2.10, gpu-box.local`) and tick what was found.
2. Review hosts, engines, services, Proxmox, Home Assistant and weather.
3. Choose the screens and their order, then **Save**. The dashboard updates live.

The PIN is random per start unless you set `server.setup_pin`. `--no-setup` disables the page's write and scan endpoints.

## Install the plugin on your device

Download `tokpaper-plugin-<version>.zip` from the [releases page](https://github.com/raman164/tokpaper/releases)
(or build it with `scripts/make-dist.sh`). It contains a `tokpaper.koplugin/` folder.

1. Connect the device over USB (or use your file manager on Android).
2. Copy `tokpaper.koplugin/` into KOReader's plugins folder:
   - Kindle, Android, PocketBook: `koreader/plugins/`
   - Kobo: `.adds/koreader/plugins/`
3. Restart KOReader, open **Tools → TokPaper → Find server automatically**, pick your server, then **Start dashboard**.

Tap the right third of the screen for the next screen, the left third for the previous one, the middle to close.
The menu also has theme, auto-rotate, orientation, refresh settings and "start automatically when KOReader opens".

## Configuration reference

The setup page writes the config for you. To edit by hand, copy [`tokpaper.example.toml`](tokpaper.example.toml) to
`tokpaper.toml` and validate it:

```sh
tokpaper check-config tokpaper.toml
```

Every section is optional; an empty file is valid. Unknown keys are rejected so typos are caught.

| Section | Key | Meaning | Default |
|---|---|---|---|
| `[server]` | `name` | Name shown when e-readers find the server (1-40 chars) | machine hostname |
| | `host` | Bind address | `0.0.0.0` |
| | `port` | HTTP port (1-65535) | `8090` (`8098` in Docker) |
| | `refresh_s` | Suggested client refresh interval, seconds | `10` |
| | `screens` | List of screens to offer, in order | automatic |
| | `setup_pin` | 4-12 digit PIN for the setup page | random each start |
| `[weather]` | `name` | Label on the dashboard | |
| | `lat`, `lon` | Coordinates (-90..90, -180..180) | |
| | `units` | `metric` or `imperial` | `metric` |
| `[[hosts]]` | `name` | Unique name | required |
| | `address` | IP or hostname | |
| | `gpu` | `none`, `local` (nvidia-smi here) or `agent` | `none` |
| | `agent_port` | Port of `tokpaper agent` on that host | `9077` |
| | `power_entity` | Home Assistant power sensor of the host's smart plug (`sensor.…`, W or kW): shows watts at the wall | none |
| | `switch_entity` | Home Assistant switch of that plug (`switch.…`): shows whether it is on | none |
| `[[engines]]` | `name` | Unique name | required |
| | `kind` | `vllm`, `llamacpp`, `ollama`, `seppia` or `openai` | required |
| | `url` | Base URL, `http://` or `https://` | required |
| `[proxmox]` | `url` | `https://host:8006` | required |
| | `token_id` | `user@realm!tokenname` | required |
| | `token_secret` | Secret, or `env:NAME` to read an environment variable | required |
| | `verify_tls` | Verify the certificate | `true` |
| | `node` | Restrict to one node | all |
| `[homeassistant]` | `url` | Home Assistant base URL | required |
| | `token` | Long-lived token, or `env:NAME` | required |
| | `verify_tls` | Verify the certificate | `true` |
| | `entities` | Whitelist of entity ids | automatic |
| | `control` | Allow tap-to-toggle of lights, plugs, switches | `false` |
| | `protect` | Entity ids that ask for confirmation first | `[]` |
| | `readonly` | Entity ids that are display-only | `[]` |
| | `hide` | Entity ids to leave off the Home screen and its totals (e.g. a plug's LED toggle) | `[]` |
| | `live_view` | Allow live camera video on `/live` (see below) | `false` |
| `[[services]]` | `name` | Unique name | required |
| | `group` | Grouping label | `other` |
| | `check` | `tcp` (needs `host` + `port`) or `http` (needs `url`) | required |
| | `timeout_s` | Check timeout | `3.0` |

Engine kinds read: `vllm` and `llamacpp` use `<url>/metrics` (start `llama-server` with `--metrics`), `ollama` uses
`<url>/api/ps`, `seppia` uses its stats endpoint, `openai` uses `<url>/v1/models` (model name only, no throughput).
An HTTP service counts as up for any status below 500.

Engine cards show live tok/s plus **TTFT** (time to first token) and separate **prefill** and **decode** tok/s, so you can see
whether a slow turn was spent reading the prompt or generating. vLLM reports all three (from its per-request histograms,
over the requests that finished since the last refresh); llama.cpp reports prefill and decode; Seppia reports its last
request.

For a GPU on another machine, run `tokpaper agent` there (read-only, one endpoint, port 9077) and set `gpu = "agent"`.

The default config path is `~/.config/tokpaper/tokpaper.toml`.

## Screens

`overview` (the glance page), `clock` (a big calm bedside clock), `gpus`, `engines`, `proxmox`, `services`, `home`,
`security`, `frontdoor` and `weather`. A screen is offered only when it has something to show. Choose and order them with `server.screens` or on the
setup page. Layouts adapt to landscape and portrait.

## Proxmox read-only token

TokPaper only needs to read. Create a dedicated user and token with the built-in **PVEAuditor** role:

```sh
pveum user add tokpaper@pve
pveum acl modify / --users tokpaper@pve --roles PVEAuditor
pveum user token add tokpaper@pve dashboard --privsep 0
```

`--privsep 0` makes the token inherit the user's permissions (read-only, thanks to PVEAuditor). The last command prints the
secret once. Keep it out of the config file:

```toml
[proxmox]
url = "https://192.0.2.20:8006"
token_id = "tokpaper@pve!dashboard"
token_secret = "env:PVE_SECRET"
verify_tls = false     # for the default self-signed certificate
```

Then set `PVE_SECRET` in the server's environment (for Docker, add it under `environment:` in `compose.yaml`).

## Home Assistant

1. In Home Assistant open your profile (bottom of the sidebar), **Security**, then **Long-lived access tokens**, and create one.
2. Give it to TokPaper on the setup page, or keep it out of the file with `token = "env:HA_TOKEN"`.

```toml
[homeassistant]
url = "http://192.0.2.30:8123"
token = "env:HA_TOKEN"
control = false                      # true = tap a light, plug or switch row to turn it on/off
protect = ["switch.workshop_plug"]   # ask first: the device shows a confirmation dialog
readonly = ["switch.freezer_plug"]   # display only: never switchable from the e-reader
```

TokPaper is read-only by default. With `control = true` only on/off for lights, plugs and switches is possible; locks, doors,
covers, climate and fans can never be controlled. Guarded rows show a small lock glyph. Works with any brand Home Assistant supports.

**Security and Front door.** When Home Assistant has an alarm panel, door and motion sensors, cameras or a doorbell, two more
screens appear. *Security* shows the alarm state, open doors, recent motion, safety sensors and camera stills. It is
display-only: TokPaper never arms, disarms or controls anything there. *Front door* shows the latest visitor picture from
the doorbell's event clips plus recent rings, people and motion. Camera pictures are kept in memory only, never on disk.

**Live video (opt-in).** With `live_view = true`, tapping the middle of the Front door screen (Android KOReader, or the
browser viewer) opens `/live`, a WebRTC view of the camera. The server passes the connection through Home Assistant, so
the token never reaches the browser. Each session is capped at 5 minutes. Leave it off if you don't need it.

**Smart plugs on rig cards.** Link a host to its smart plug and the Overview and GPUs screens show the watts it draws at
the wall:

```toml
[[hosts]]
name = "gpu-box"
address = "192.0.2.10"
gpu = "agent"
power_entity = "sensor.gpu_box_plug_current_consumption"
switch_entity = "switch.gpu_box_plug"

[homeassistant]
# ...
protect = ["switch.gpu_box_plug"]                       # a rig's plug is a hard power cut: ask first
hide = ["switch.gpu_box_plug_led", "switch.gpu_box_plug_auto_update_enabled"]
```

## TV wall

Open `http://<your-server>:8098/wall` on a TV or big monitor for several screens at once in a grid. Options:
`?s=overview,engines,gpus` picks the screens and `?theme=dark|paper|paper-color` the theme.

## Security notes

- **LAN only.** TokPaper is meant for your home network. Do not expose it to the internet. There is no cloud service and no
  telemetry; the only outside request is to Open-Meteo (and its geocoder when you search for a city) if you enable weather.
- **Tokens stay on the server.** Proxmox and Home Assistant secrets are never sent to the e-reader and are masked in the
  setup page. Use `env:NAME` to keep them out of the file entirely. The config file is written with mode 0600.
- **Setup PIN.** Every write or scan request needs the PIN. Five wrong PINs lock the endpoints for 60 seconds.
- **Scans stay private.** The scanner only accepts private address ranges and at most a /22, and only probes hosts you list.
- **Safe control.** Toggles are off by default, need a custom header (no browser CSRF), are rate-limited, and honour the
  ask-first and display-only guards.
- **Discovery** answers only an exact probe, replies to the sender only and is rate-limited. Disable it with `--no-discovery`.

## Troubleshooting

- **The device cannot find the server.** Make sure it is on the same Wi-Fi/subnet, then type the address by hand:
  **Tools → TokPaper → Server address…**, for example `http://192.0.2.10:8098`. Discovery uses UDP broadcast on port 48090;
  guest Wi-Fi and client isolation block it, and Docker needs `network_mode: host`.
- **Check the server is up:** open `http://<server>:8098/health` in a browser; it answers `ok`. Allow TCP 8098 and UDP 48090
  through the server's firewall.
- **A source shows an error.** Run `tokpaper check-config tokpaper.toml`, then `tokpaper snapshot --config tokpaper.toml`
  to see the raw data and per-source errors.
- **Setup PIN lost.** Restart the server to get a new one, or set `server.setup_pin`.
- **Screen stuck or ghosting on e-ink.** The plugin does a full refresh every N updates (configurable in its menu).

## Contributing

Issues and pull requests are welcome at <https://github.com/raman164/tokpaper>. The server is Python 3.11+ with Pillow as its
only dependency; the plugin is plain Lua for KOReader. Please keep the code generic: no personal data, no real addresses.
Run `scripts/make-dist.sh` to build the plugin zip and source archive.

## License

TokPaper is licensed under **AGPL-3.0-or-later** (see `LICENSE`). Third-party notices are in [NOTICE.md](NOTICE.md):
the bundled IBM Plex Sans font is under the SIL Open Font License 1.1, and KOReader is AGPL-3.0.
