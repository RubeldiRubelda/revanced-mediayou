# revanced-mediayou (RadioRescue)

Experimental HTTP compatibility proxy for legacy MediaU internet radios. Developed against the Soundmaster IR6000SW. No firmware modifications required.

## Docker Compose

Copy `.env.example` to `.env`, set RADIO_IP to your radio's IPv4 address, and run:

```sh
docker compose up -d --build
docker compose logs -f
```

The proxy listens on host TCP port 80. Restrict access to your local network. In AdGuard Home, point selected MediaU domains at the Docker host (prefer client-specific rules). Start with file.mediayou.net. The other supported hosts are data2.mediayou.net, data2.27401008.net, b1.mediayou.net and www.27401008.net. Leave firmware update, Apple and actual audio streaming domains alone. The proxy resolves its upstream independently to avoid rewrite loops.

## Features

- HTTP GET forwarding to allowlisted MediaU servers.
- Experimental Ebikon weather: adds a city to the Swiss list, fetches a Lucerne binary template and replaces current temperature, apparent temperature, humidity and five days of temperature highs/lows with Open-Meteo data.
- Ten-minute weather cache.
- Optional private recording of original responses (disabled by default).
- Redacted request logs (no query strings).

Set WEATHER_ENABLED=false to disable modifications. Select an original city on the radio first. Set RECORD_ENABLED=true only when debugging and keep the recordings private. Restart/recreate after changing environment settings: `docker compose up -d`.

## Limitations

Other weather fields, including icons, are inherited from the Lucerne template and may be inaccurate. Still dependent on MediaU; not a complete emulator. HTTP only, no POST or TLS interception. Firmware update checks are forwarded without modification. The original standby freeze has not been conclusively fixed. Do not expose the proxy publicly. Recordings may contain identifiers or credentials; never publish them.

Weather data: [Open-Meteo](https://open-meteo.com/). Unofficial project, not affiliated with MediaU or Soundmaster.
