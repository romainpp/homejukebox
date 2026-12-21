# 🎵 HomeJukebox

A self-hosted, mobile-first web interface for your Sonos system. Guests on your
local network can browse your music library, Sonos playlists and favorites, add
tracks to the queue, see what's playing, and control playback — all from their
phone's browser. No app install, no Sonos account needed.

## Features

- **Now Playing** — live view of the current track, album art, progress bar
- **Full playback control** — play/pause, skip, previous, stop, seek, volume, mute
- **Queue management** — see the full queue, jump to any track, remove tracks, clear
- **Browse** — Quick picks (⭐ Favorites and 📻 Sonos playlists, where streaming
  services like Apple Music, Qobuz and Tidal appear) plus your NAS library:
  Artists / Albums / Tracks / Genres / Imported playlists
- **Search** — search across tracks, albums, artists, Sonos playlists and
  favorites at once
- **Speaker & group selector** — switch between rooms and Sonos groups from
  the dropdown in the header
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
- **Deployment:** prebuilt Docker image (GitHub Container Registry, built
  automatically by GitHub Actions on every push), `host` networking for UPnP discovery.

## Prerequisites

- A Sonos system on your local network
- A UGREEN NAS (or any Linux box) with Docker / Container Manager installed
- Your music either:
  - stored on the NAS and indexed by Sonos (Settings → Music Library in the Sonos app), and/or
  - available via streaming services added to your Sonos (their playlists/favorites
    will show up under "Sonos playlists" and "Favorites")

## Deployment on UGREEN NAS

A prebuilt Docker image is published automatically to **GitHub Container
Registry** on every push to `main` (see `.github/workflows/docker-image.yml`).
Installing on the NAS needs **no git, no source files, and no build** — just one
small compose file.

### 1. One-time: make the image package public

GitHub publishes container packages as **private** by default, even for public
repos. Once the first workflow run has finished (see the repo's **Actions** tab):

1. Open https://github.com/romainpp?tab=packages
2. Click the **homejukebox** package → **Package settings**
3. Under **Danger Zone**, click **Change visibility** → choose **Public**

### 2. Install on the NAS

SSH into the NAS and run:

```bash
mkdir -p /volume1/docker/homejukebox && cd /volume1/docker/homejukebox
cat > docker-compose.yml <<'EOF'
services:
  homejukebox:
    image: ghcr.io/romainpp/homejukebox:latest
    container_name: homejukebox
    restart: unless-stopped
    network_mode: host
    environment:
      PORT: "3366"
      # SONOS_IP: "192.168.1.100"
      # SONOS_ROOM: "Living Room"
EOF
docker compose pull
docker compose up -d
```

### 3. Open the interface

Find your NAS's IP address (e.g. `192.168.1.10`), then open in any browser on
your local network:

```
http://<NAS-IP>:3366
```

That's it. Anyone on your LAN can now open that URL and start queuing music.

### Updating after pushing new code to GitHub

Every push to `main` triggers a new image build. On the NAS:

```bash
cd /volume1/docker/homejukebox
docker compose pull && docker compose up -d
```

The header shows the running version and commit (e.g. `v1.3.0 · eca9a8e`).
Compare the commit with the latest one on the repo page to confirm the NAS is
up to date. The frontend is served with `Cache-Control: no-cache`, so a normal
page reload is enough to pick up updates.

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

## Preparing for guests (stocking Favorites)

Guests can't search the full Apple Music / Qobuz / Tidal catalogs through
HomeJukebox — Sonos doesn't expose those catalogs to third-party apps. But
anything you heart or playlist in the Sonos app becomes available to them,
played through Sonos's native (reliable, full-quality) service integrations:

1. Open the **Sonos app** and search Apple Music, Qobuz, Tidal, … as usual.
2. Tap the **heart** on tracks or albums you want guests to have — they land in
   **Favorites** (HomeJukebox → Browse → ⭐ Favorites).
3. Or create **Sonos Playlists** (e.g. "Party", "Dinner") from any service —
   they appear under Browse → 📻 Sonos playlists.
4. Guests open HomeJukebox, pick their speaker/group in the header dropdown,
   then browse the Quick picks or use Search (All) and tap **+** to queue.

Tips:
- Heart whole **albums**, not just single tracks, so guests have options.
- If Favorites or Sonos playlists is empty, HomeJukebox shows these
  instructions right in the app.
- Guests with their own subscriptions can also cast directly to your Sonos:
  Apple Music via **AirPlay**, Tidal via **Tidal Connect**, Qobuz via
  **Qobuz Connect** — no HomeJukebox needed for them.

## Usage

1. Open `http://<NAS-IP>:3366` on your phone (connected to your Wi-Fi/LAN).
2. **Browse** or **Search** to find music.
3. Tap **▶** to play a track (or album/playlist) immediately, or **+** to add
   it to the queue for later.
4. Go to **Queue** to see what's coming up, tap **▶** on any track to play it now.
5. Use the **Playing** tab to control playback and volume.

The selected speaker/group is kept in memory only — after a container restart
it falls back to `SONOS_IP` / `SONOS_ROOM` or the first discovered speaker.
To control a single speaker that is part of a group, ungroup it in the Sonos
app first (transport commands only work on group coordinators).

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

Common issues: port 3366 already in use (change `PORT`), or image pull errors
(`unauthorized` / `permission denied` → make the GHCR package public, see
Deployment step 1).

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
