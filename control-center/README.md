# ReVanced MediaYou Control Center

Experimental integrated deployment: MediaYou proxy, configurable Swiss weather locations, DLNA/MP3 casting and authenticated dashboard with playback controls. The main branch is unchanged.

Copy .env.example to .env and configure your own addresses and password (16 characters minimum). Create config/ and make it writable by UID 65534 (chown 65534:65534 config; chmod 755 config). Run docker compose up -d --build here. Open the panel at port 8092. HTTP Basic authentication is for a trusted LAN only; use HTTPS otherwise.

Use distinct proxy and cast ports for testing alongside older containers. Select ReVanced Control Center in Metrolist. Do not run both cast renderers against the same radio simultaneously. For real DNS rewrites the proxy must ultimately listen on port 80; stop the original proxy before switching. The proxy status may be 403 by design, as access is restricted to the radio.

Weather locations are stored in config/weather.json. Add a custom ID and use a known Swiss template (e.g. 2866 Lucerne). Only temperature, apparent temperature, humidity and daily min/max fields are updated; other weather fields remain from the template. No arbitrary countries supported yet.

Active seeking, process cancellation and pause/resume are experimental and require hardware testing. Radio-side skip, UPnP event subscriptions, cover relay and automatic detection of controller disconnects are not implemented. No Docker socket is exposed. No local credentials or private configuration should be committed.
