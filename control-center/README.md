# ReVanced MediaYou Control Center (development preview)

A single Docker Compose deployment with separate proxy, casting and administration modules. The existing main branch is not replaced.

## Roadmap
- Configurable weather locations (city ID, country, template ID, latitude, longitude, timezone), persisted in JSON or SQLite.
- Cast renderer with active seek, pause/resume, cancellation and accurate playback position.
- Album art relay and radio button compatibility, subject to hardware/client support.
- Authenticated local dashboard with health, configuration and diagnostics; no Docker socket.
- No private addresses, credentials or recording data in source control.

## Current preview
The panel checks the existing proxy and cast bridge HTTP endpoints. It does not yet modify their settings. Run it alongside your working services, not instead of them.

Copy .env.example to .env, set the addresses and a strong panel password, then run docker compose --env-file .env -f compose.yaml up -d --build from this directory. Browse to http://YOUR_SERVER:8092. HTTP basic authentication is intended for a trusted LAN only; use HTTPS for other access. The proxy check reports whether an HTTP response was received, not whether upstream forwarding works.
