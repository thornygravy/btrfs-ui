<p align="center">
  <img src="docs/logo.png" alt="btrfs-ui logo" height="100">
</p>
  
<h1 align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/wordmark-dark.png">
    <img src="docs/wordmark-light.png" alt="btrfs-ui" height="56">
  </picture>
</h1><br>

<p align="center">
  A web UI for managing btrfs on headless servers, packaged in a lightweight docker container.<br>
  Supports space and device health, subvolumes and snapshots, snapper, scrub, balance, defrag and trim.
</p><br>

<table>
  <tr>
    <td>
      <a href="docs/screenshots/overview-light.png"><picture>
        <source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/overview-dark.png">
        <img src="docs/screenshots/overview-light.png" alt="Overview tab" width="400">
      </picture></a>
    </td>
    <td>
      <a href="docs/screenshots/subvolumes-light.png"><picture>
        <source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/subvolumes-dark.png">
        <img src="docs/screenshots/subvolumes-light.png" alt="Subvolumes tab" width="400">
      </picture></a>
    </td>
  </tr>
  <tr>
    <td>
      <a href="docs/screenshots/snapper-light.png"><picture>
        <source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/snapper-dark.png">
        <img src="docs/screenshots/snapper-light.png" alt="Snapper tab" width="400">
      </picture></a>
    </td>
    <td>
      <a href="docs/screenshots/maintenance-light.png"><picture>
        <source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/maintenance-dark.png">
        <img src="docs/screenshots/maintenance-light.png" alt="Maintenance tab" width="400">
      </picture></a>
    </td>
  </tr>
</table>
<br>
This app bridges the gap between running a whole desktop gui and only using cli commands. It's about time btrfs had a dedicated lightweight container to manage your headless servers from a browser. <br><br>

Obviously we're in the super early stages of this project and using Claude to help, but welcome to all help. If you have any idea, or experience a bug, please feel free to contribute.
<br><br>

## Features

- **Overview**: raw/allocated/used/free space, allocation by profile, per-device size and
  error counters, scrub and balance state, raw `filesystem usage`.
- **Subvolumes**: list with snapshot / read-only / mounted flags and creation time,
  sizes when quotas are enabled, create, snapshot, toggle read-only, delete.
- **Maintenance**: scrub (start, cancel, resume), balance with usage filters, defragment
  (with optional recompression), trim, and a list of background jobs with their output.
- **Snapper**: list, create and delete snapshots, compare two snapshots, edit the
  timeline/number retention settings, run cleanup.
- **Schedules**: take snapshots on a schedule and keep only the newest few, or run a
  scrub, balance or trim on a schedule. Needs the `/data` volume, see below.
- **Notifications**: optionally send a webhook message (for example to Home Assistant)
  when a scrub finds errors or a scheduled snapshot, scrub, balance or trim fails. See below.
- **MQTT**: optionally publish scrub, balance, trim, defrag, space and device error status
  to an MQTT broker, so Home Assistant shows btrfs-ui as a device. See below.

Not included compared with btrfs-assistant: deduplication (bees/duperemove),
btrfsmaintenance configuration, enabling or disabling quotas, snapper rollback, and
adding or removing devices.
<br><br>

## Docker Compose

   ```yaml
   services:
     btrfs-ui:
       image: ghcr.io/thornygravy/btrfs-ui:latest
       container_name: btrfs-ui
       ports:
         - 8008:8008
       cap_add:
         - SYS_ADMIN           # required for btrfs ioctls (subvolume delete, scrub, balance, ...)
       security_opt:
         - no-new-privileges:true
       environment:
         - TZ=America/New_York
         - BTRFS_UI_PASSWORD=change-me
         # - BTRFS_UI_READONLY=1                # browse only, no changes
         # - BTRFS_UI_COOKIE_SECURE=1           # set when served over HTTPS
         # - BTRFS_UI_WEBHOOK_URL=http://<home-assistant-ip>:8123/api/webhook/your-id  # msg scrub errors and schedule fails
         # - BTRFS_UI_WEBHOOK_SCRUB_OK=1        # also msg when a scrub finishes clean
       volumes:
         - /mnt/btrfs-root:/mnt/btrfs-root     # top level (subvolid=5) to make subvolumes reachable
         - /var/lib/btrfs:/var/lib/btrfs     # scrub history
         - ./data:/data     # schedules and their history (optional)
         # - /etc/snapper:/etc/snapper     # only for the Snapper tab
         # - /mnt/btrfs-root/@data:/mnt/btrfs-root/@data     # each config directory
       restart: unless-stopped
   ```

Change the password (the container refuses to start otherwise), then open `http://<your-server-ip>:8008` in a browser.
<br><br>

## Configuration

All through environment variables.

| Variable | Default | |
| --- | --- | --- |
| `BTRFS_UI_PASSWORD` | – | **Required** unless auth is off. |
| `BTRFS_UI_PASSWORD_FILE` | – | Read the password from a file (Docker secret). |
| `BTRFS_UI_AUTH` | `on` | `off` disables the login (only if something in front already authenticates). |
| `BTRFS_UI_READONLY` | off | `1` = view everything, change nothing. |
| `BTRFS_UI_COOKIE_SECURE` | off | `1` when served over HTTPS. |
| `BTRFS_UI_SECRET` | kept in `/data/secret` | Session signing key. If you leave it out, one is created and kept in `/data`, so logins survive restarts. Without a `/data` volume it is random on every start and a restart logs you out, so mount `/data` or set this. |
| `BTRFS_UI_HOST` / `BTRFS_UI_PORT` | `0.0.0.0` / `8008` | Listen address inside the container. |
| `BTRFS_UI_SNAPPER_ROOT` | – | Experimental, see above. |
| `BTRFS_UI_DATA_DIR` | `/data` | Where schedules and the session key are saved. |
| `BTRFS_UI_WEBHOOK_URL` | – | Where to send a JSON message when a scrub finds errors or a schedule fails, for example a Home Assistant webhook. |
| `BTRFS_UI_WEBHOOK_SCRUB_OK` | off | `1` = also send a message when a scrub finishes with no errors. |
| `TZ` | `UTC` | Container time zone. Schedule times, and the times snapper and scrub show, follow it. |

<br><br>

## Requirements

| Setting | Why |
| --- | --- |
| `cap_add: SYS_ADMIN` | btrfs ioctls (delete subvolume, scrub, balance, defrag, trim) are refused without it. |
| Bind mounts of your btrfs mount points | The container only sees what you mount into it. Use the **same path as on the host**. |
| `/var/lib/btrfs` from the host | btrfs stores scrub history there. Without it the UI cannot see past scrubs and says "never run". |
| `/etc/snapper` (optional) | Only for the Snapper tab. |
| `/data` (optional) | For the Schedules tab, which keeps your schedules and what they have run. It also keeps you logged in across restarts. |

No `/dev` access is needed. It runs as root inside the container, which btrfs requires.

Start the container after the filesystems are mounted on the host. A mount added later
is not visible to a container that is already running.<br><br>

### Scrub history

`btrfs scrub status` reads its history from `/var/lib/btrfs/scrub.status.<UUID>`, and
that file lives on the host. The compose file bind-mounts the host's `/var/lib/btrfs`
into the container, so the UI shows scrubs that were started elsewhere (a cron job, a
shell) as well as the ones you start here. If you replace that mount with a Docker volume
or drop it, the container sees an empty directory and every filesystem reports
"never run".<br><br>

### Snapper

Snapper is run directly (`snapper --no-dbus`), so no daemon or D-Bus is needed. Create
configs on the host as usual (`snapper -c data create-config /mnt/btrfs-root/@data`); the
UI manages the snapshots, not the config creation.

Share the configs with the container by mounting `/etc/snapper` (uncomment that line in
the compose file). Each config also names a directory (`SUBVOLUME=` in
`/etc/snapper/configs/<name>`), and that exact path has to exist inside the container. If
it is inside a filesystem you already mount, like `/mnt/btrfs-root/@data` above, there is
nothing more to do. If it is somewhere else, mount it at the same path as on the host:

```yaml
volumes:
  - /etc/snapper:/etc/snapper
  - /srv/photos:/srv/photos      # a config with SUBVOLUME="/srv/photos"
```
<br>

### Schedules

The Schedules tab runs jobs on a schedule (hourly, daily, weekly or monthly): a
snapshot of a subvolume, a scrub, a balance or a trim.

<p>
  <a href="docs/screenshots/schedules-light.png"><picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/schedules-dark.png">
    <img src="docs/screenshots/schedules-light.png" alt="Schedules tab" width="600">
  </picture></a>
</p>

Snapshots are read-only and are named `prefix-YYYY-MM-DD_HHMM` in a folder you pick.
After each new snapshot, the ones beyond the number you chose to keep are deleted. Only
snapshots that schedule made are ever touched (matching name, read-only, a snapshot of
the same subvolume), so anything you made by hand in that folder is left alone. A scrub
is skipped if one is already running.

A balance only rewrites chunks that are less full than the percentages you choose (the
dialog starts at 10% for data and 5% for metadata), so it stays gentle. It is skipped if
a balance or a scrub is already running. A trim runs `fstrim` and is skipped on devices
that do not support it.

Schedules and a short history are saved in `/data`, which is why the compose file mounts
`./data:/data`. Without it the tab says so and nothing is scheduled. Times are the
container's time, so set `TZ` in the compose file. If the container was down when a run
was due, it runs once when the container starts. In read-only mode schedules are shown
but never run.

Scrubs started by cron or OMV still show up in the UI (it reads `/var/lib/btrfs`), but
btrfs-ui does not manage those schedules. If something else already snapshots or scrubs
on a schedule, use one or the other so you do not get doubles.<br><br>

### Notifications

Set `BTRFS_UI_WEBHOOK_URL` and btrfs-ui sends a small JSON message to that address when
something needs attention. It looks at `btrfs scrub status` once a minute, so a scrub started
by hand, by a schedule or by cron is covered. **Settings → Notifications** has a tick box for
each kind of message and a button that sends a test message. Your choices are saved in the
`/data` volume.

| Tick box | `event` | Sent when | Default |
|---|---|---|---|
| Scrub Started | `scrub_started` | a scrub starts | off |
| Scrub Errors | `scrub_errors` | a scrub finishes with errors | on |
| Clean Scrubs | `scrub_ok` | a scrub finishes with no errors | off |
| Schedule Failures | `schedule_failed` | a scheduled snapshot, scrub, balance or trim fails | on |
| – | `test` | you press Test | always |

Every message has the same four fields, and `filesystem` is the name of the filesystem it
is about:

```json
{"event": "scrub_started", "title": "Scrub started on tank", "message": "A scrub started on tank. The disks will be busy and slower until it finishes.", "filesystem": "tank"}
{"event": "scrub_errors", "title": "Scrub found errors on tank", "message": "The scrub on tank finished with errors: csum=3 (corrected 3, uncorrectable 0, unverified 0).", "filesystem": "tank"}
{"event": "scrub_ok", "title": "Scrub finished on tank", "message": "The scrub on tank finished with no errors.", "filesystem": "tank"}
{"event": "schedule_failed", "title": "Snapshot of @data failed on tank", "message": "cannot snapshot '/mnt/tank/@data': No space left on device", "filesystem": "tank"}
{"event": "test", "title": "btrfs-ui test message", "message": "If you can read this, notifications from btrfs-ui work.", "filesystem": null}
```

For Home Assistant, create an automation with a webhook trigger and a notify action.
The webhook ID is the only secret, so make it long and random:

```yaml
alias: btrfs-ui
triggers:
  - trigger: webhook
    webhook_id: btrfs-ui-change-this-to-something-long
    allowed_methods:
      - POST
    local_only: true
actions:
  - action: notify.mobile_app_your_phone
    data:
      title: "{{ trigger.json.title }}"
      message: "{{ trigger.json.message }}"
```

To treat the messages differently, check `trigger.json.event` in a condition. `local_only`
keeps the webhook closed to the internet, which is fine because btrfs-ui reaches it from your
local network.

Then set `BTRFS_UI_WEBHOOK_URL=http://192.168.1.10:8123/api/webhook/btrfs-ui-change-this-to-something-long`
(your Home Assistant address). Use an IP address or a DNS name the container can
resolve: `localhost` is the container itself, and `.local` names often do not work
inside Docker.

Only the host is ever shown in the UI, and the address is never written to the logs. A
scrub that finishes while the container is down is not reported.
<br><br>


### MQTT

btrfs-ui can also publish to an MQTT broker, and Home Assistant picks it up with MQTT
discovery: the device and its entities appear on their own, with nothing to write in Home
Assistant. Turn it on in **Settings → MQTT**. It needs the `/data` volume, which is where the
settings are saved, and it has no environment variables.

| Setting | |
|---|---|
| Enabled | Turns publishing on. |
| TLS | Connect with TLS. The broker's certificate is checked, so a self-signed one is refused. |
| Broker, Port | The address of your MQTT broker and its port (`1883` by default). |
| Username, Password | If the broker needs a login. The password is saved in `/data/mqtt.json` (readable by root only) and is never sent back to the browser. |
| Discovery Prefix | `homeassistant`, unless you changed it in the Home Assistant MQTT integration. |
| Device Name | The name of the device in Home Assistant. |
| Update Frequency | Seconds between updates (`30` by default). Space and device errors are only read every 5 minutes. |

The Status line says Connected, or why it is not. **Test** tries the broker with what is on
the screen before you save.

Every filesystem gets these entities, named after its label (or its mount point if it has
none):

| Entity | Shows |
|---|---|
| Scrub Status, Scrub Progress | The scrub state and its percent done. The attributes have the time left, the rate and the error summary. |
| Balance Status, Balance Progress | Idle, or the balance state and its percent done. |
| Trim Status, Defrag Status | Idle, Running, Done, Failed or Cancelled, with the output in the attributes. Only for runs started from btrfs-ui. |
| Space Used | Percent of the raw size used. The attributes have the sizes and profiles. |
| Device Errors | The total of every device's error counters, with each device in the attributes. |
| Problem | **On** when the last scrub finished with errors, a device has reported errors, or a device is missing. The `reasons` attribute says which. |

The device error counters stay until you reset them with `btrfs device stats -z`, so Problem
stays on until then. When btrfs-ui stops, its entities show as unavailable.

To get a message when Problem turns on:

```yaml
alias: btrfs-ui problem
triggers:
  - trigger: state
    entity_id: binary_sensor.tank_problem
    to: "on"
actions:
  - delay: 2   # the attributes can arrive a moment after the state
  - action: notify.mobile_app_your_phone
    data:
      title: "btrfs-ui: problem on tank"
      message: "{{ state_attr(trigger.entity_id, 'reasons') | join('. ') }}"
```

Use your own entity ID (it follows the filesystem name).
<br><br>

## Security

This UI can delete subvolumes and snapshots and start long, heavy operations, so treat
it like root access to the storage.

- The container refuses to start without a password (or with an obvious placeholder).
  Login attempts are rate limited.
- The compose file publishes port 8008 so you can reach the UI from anywhere on your
  LAN. Keep it on your LAN and do not forward the port to the internet. The password is
  sent in clear text over plain HTTP; if you want HTTPS, put a reverse proxy in front
  (Caddy, nginx, Traefik) and set `BTRFS_UI_COOKIE_SECURE=1`.
- The session cookie is `HttpOnly` and `SameSite=Strict`, and every change needs a
  custom request header, which blocks cross-site requests.
- You stay logged in for 12 hours after your last visit, or 30 days if you tick "keep me
  logged in". Changing the password logs everyone out. Logging out only clears that
  browser, so do not tick it on a computer you do not trust.
- Every path you type is resolved and must end up inside a mounted btrfs filesystem
  (`..` and symlinks that leave it are rejected). Commands are run without a shell.
- Deleting is refused for the top-level subvolume, the default subvolume and anything
  mounted in the container.
- `BTRFS_UI_READONLY=1` is a good way to try it out: everything is visible, nothing can
  be changed.
  <br><br>
  

## Build it yourself

Clone or download this repository, then in `docker-compose.yml` replace the `image:`
line with `build: .`. Start it with `docker compose up -d --build`.
<br><br>


## Troubleshooting

- **"No btrfs filesystems are mounted inside this container"**: the container only sees
  paths you bind-mount. Mount the filesystem into it and restart the container.
- **Scrub says "never run"**: the host's `/var/lib/btrfs` is not mounted into the
  container, or that filesystem really has no scrub history. Compare the UUID on the
  Overview tab with the file names in `/var/lib/btrfs` on the host.
- **An update does not show up**: run `docker compose pull && docker compose up -d` and
  check the version in the footer. If you build it yourself, add `--build` instead.
- **Snapper tab is empty**: see "Snapper" above; the configs and the snapshotted
  directories both have to be mounted at the same paths as on the host.
- **Schedules tab says schedules are off**: mount a folder at `/data` (`- ./data:/data`
  in the compose file) and restart the container.
- **The test message fails**: the message in the UI says why. "HTTP 404" usually means
  the webhook ID does not match the automation, and "Could not reach" means the address
  is wrong or not reachable from inside the container.
  <br><br>
  

## Development

```sh
pip install -r requirements.txt pytest
python -m pytest tests            # parsers, API, and a loopback-btrfs integration test (needs root)

BTRFS_UI_AUTH=off BTRFS_UI_PORT=8008 python -m app      # run without Docker
```

The parsers are tested against output captured from btrfs-progs 6.6.3 and snapper
0.10.6 (`tests/fixtures`). The integration tests create a btrfs filesystem on a
loopback file and are skipped when that is not possible.
<br><br>

## License

[AGPL-3.0](LICENSE)
