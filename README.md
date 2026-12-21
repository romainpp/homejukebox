# 🎵 HomeJukebox

A self-hosted, mobile-first web interface for your Sonos system. Guests on your
local network can browse your music library, Sonos playlists and favorites, add
tracks to the queue, see what's playing, and control playback — all from their
phone's browser. No app install, no Sonos account needed.

## Features

- **Now Playing** — live view of the current track, album art, progress bar
- **Full playback control** — play/pause, skip, previous, stop, seek, volume, mute
- **Queue management** — see the full queue, jump to any track, remove tracks, clear
- **Browse** — drill into Artists / Albums / Tracks / Genres / Imported playlists /
  Sonos playlists / Favorites (includes streaming services like Spotify, Apple Music,
  TuneIn radio, etc.)
- **Search** — search your Sonos music library by track, album or artist
- **Mobile-first** — designed for phones, works great on desktop too
- **Local only** — talks directly to your Sonos speaker over UPnP, no cloud

## Architecture

```
Guest's phone  →  HTTP  →  HomeJukebox (Docker on your NAS)  →  UPnP/SOAP  →  Sonos speaker
     browser                  FastAPI + SoCo (Python)              local network
```

- **Backend:** Python / FastAPI / [SoCo](https://github.com/SoCo/SoCo) — discovers
  and controls Sonos speakers on the local network.
- **Frontend:** vanilla HTML/CSS/JS single-page app (no build step, no CDN).
- **Deployment:** single Docker container, `host` networking for UPnP discovery.

## Prerequisites

- A Sonos system on your local network
- A UGREEN NAS (or any Linux box) with Docker / Container Manager installed
- Your music either:
  - stored on the NAS and indexed by Sonos (Settings → Music Library in the Sonos app), and/or
  - available via streaming services added to your Sonos (their playlists/favorites
    will show up under "Sonos playlists" and "Favorites")

## Deployment on UGREEN NAS

The `docker-compose.yml` builds directly from this GitHub repository — you only
need that one file on your NAS, nothing else.

### 1. Put the code on GitHub

Create a repository (e.g. `romainpp/homejukebox`) and push this project to it.
The repo must be **public** for the NAS to build from it without Git credentials
(or configure Git credentials on the NAS for a private repo).

### 2. Create a folder on your NAS with only the compose file

```bash
mkdir -p /volume1/docker/homejukebox
cd /volume1/docker/homejukebox
```

Copy `docker-compose.yml` into that folder (via SMB, `scp`, or the UGREEN Files
app). No other files are needed — Docker clones the repo from GitHub at build time.

### 3. Build and start

SSH into your NAS (or use the Terminal in Container Manager) and run:

```bash
cd /volume1/docker/homejukebox
docker compose up -d --build
```

### 4. Open the interface

Find your NAS's IP address (e.g. `192.168.1.10`), then open in any browser on
your local network:

```
http://<NAS-IP>:3366
```

That's it. Anyone on your LAN can now open that URL and start queuing music.

### Updating after pushing new code to GitHub

```bash
cd /volume1/docker/homejukebox
docker compose up -d --build
```

If the rebuild seems to use stale code, force it:

```bash
docker compose build --no-cache && docker compose up -d
```

### Configuration (optional)

Edit `docker-compose.yml` to customize:

| Variable     | Default | Description |
|-------------|---------|-------------|
| `SONOS_IP`   | *(empty)* | Pin a specific speaker by IP (e.g. `"192.168.1.100"`). Useful if auto-discovery fails or you have multiple speakers. |
| `SONOS_ROOM` | *(empty)* | Pick a speaker by room name (e.g. `"Living Room"`). |
| `PORT`       | `3366`  | Port to serve the web interface on. |

After changing values, restart:

```bash
docker compose up -d
```

### Finding your Sonos speaker's IP

Open the Sonos app → **Settings → System → About My System** — each player lists
its IP address. Alternatively, check your router's DHCP client list.

## Usage

1. Open `http://<NAS-IP>:3366` on your phone (connected to your Wi-Fi/LAN).
2. **Browse** or **Search** to find music.
3. Tap **+** to add a track (or a whole album/playlist) to the queue.
4. Go to **Queue** to see what's coming up, tap **▶** on any track to play it now.
5. Use the **Playing** tab to control playback and volume.

### Tips for parties

- Add a bunch of tracks to the queue ahead of time — guests can keep adding.
- The volume control applies to the whole Sonos group, so no single speaker
  gets blasted.
- To restrict guests to "add only" mode, you can put the app behind a reverse
  proxy that blocks the `/api/control/*` endpoints, or simply not share the
  "Playing" tab URL (though the API remains accessible — this app trusts your LAN).

## Troubleshooting

### "Not connected to a Sonos speaker"

- **Most common cause:** the container is not using host networking. Make sure
  `network_mode: host` is set in `docker-compose.yml` (it is by default).
- Verify your Sonos speaker is powered on and on the same network/VLAN as the NAS.
- Try setting `SONOS_IP` to your speaker's IP address explicitly.
- Some NAS firewall settings block UPnP (UDP port 1900). Allow it, or use `SONOS_IP`.

### Browse shows empty categories

- For NAS music: make sure Sonos has indexed your share (Sonos app → Settings →
  Music Library). It can take a while on first index.
- For streaming: add the service to Sonos and create playlists/favorites in the
  Sonos app — they appear under "Sonos playlists" and "Favorites".

### Album art not showing

- Album art is served directly by the Sonos speaker. If the browser can't reach
  the speaker's IP (e.g. different VLAN/subnet), art will be missing but playback
  still works.

### Container keeps restarting

```bash
docker compose logs homejukebox
```

Common issues: port 3366 already in use (change `PORT`), or Python dependency
errors (rebuild with `docker compose build --no-cache`).

## Development

```bash
# Install dependencies
pip install -r requirements.txt

# Run locally (requires being on the same network as your Sonos)
uvicorn app.main:app --reload --port 3366
```

Then open `http://localhost:3366`.

## Security note

This app is designed for **trusted local networks** (your home LAN). It has no
authentication — anyone who can reach the port can control your Sonos. Do not
expose it to the internet. If you need guest access from outside your LAN, put it
behind a VPN (e.g. Tailscale, WireGuard) rather than port-forwarding.

## License

MIT — do whatever you want with it.
