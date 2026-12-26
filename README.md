# Connection Guardian

**Can I still make my connection if the first flight arrives 23 minutes late?**

On the sample trip from Seattle to Boston, I need 18 minutes to get between gates in Chicago and want 5 minutes in reserve. At first I have 17 minutes to spare. A delay turns that into a 6-minute shortfall. The same report arrives twice. My watch warns me once.

This is a personal, rule-based agent for [Fly.io Hack-mas](https://fly.io/hackmas/). The agent runs on a Fly.io Sprite. A Sprites **Custom API connector** reads a separate, authenticated synthetic boarding desk. The desktop view only draws the decisions the agent sends it.

All flights, gates, walk times and updates are fictional. This is a six-reading demonstration. It neither queries an airline nor makes reservations. The warning appears in the live dashboard and the console. There is no mobile push service.

## Try a flight in a minute

Use Python 3.9 or newer. The watch, test suite and synthetic provider use the standard library. The dashboard needs Pillow and an installed Avenir Next or DejaVu Sans font family. The recorder also needs FFmpeg with libx264.

```sh
python3 -m unittest -v
python3 guardian.py --interval 0
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install -r requirements.txt
python3 guardian.py --interval 6 | python3 display.py --hold 30
```

Open [the local monitor](http://127.0.0.1:8721/) while the command runs. The display labels offline runs. To see how a faster transfer changes the first warning, try `python3 guardian.py --walk 10 --reserve 5 --interval 0`.

## How the watch decides

The latest acceptable gate arrival is the boarding cutoff minus my reserve and walk. The margin is that target minus the first flight's expected gate arrival. Both timestamps must include an offset. The comparison works across midnight. A negative fraction of a minute rounds down, so a shortfall cannot become a green zero.

| Reading | Incoming event | Accepted arrival | Boarding closes | Margin | Action |
| --- | --- | --- | --- | --- | --- |
| 1 | Initial plan | 17:20 | 18:00 | +17 min | Watch |
| 2 | Arrival slips 23 min | 17:43 | 18:00 | −6 min | Warn once |
| 3 | Second copy | 17:43 | 18:00 | −6 min | Ignore |
| 4 | Earlier cutoff | 17:43 | 17:55 | −11 min | Update without a second warning |
| 5 | Old plan delivered late | 17:43 | 17:55 | −11 min | Keep the newer cutoff |
| 6 | Later cutoff | 17:43 | 18:15 | +9 min | Announce recovery once |

Every event is a complete snapshot for one flight pair. Increasing revisions determine order. SQLite commits each change and its notice together. A second reader, retry or restart using the same database cannot create a second notice for that transition. A new risk after recovery can generate a new warning. The console is a live view, so a process exit after a commit can interrupt its output. The durable record remains in the database.

Use `--db trip.sqlite` to persist one watch. Start with a fresh file for each independent replay. A changed trip or walk plan needs its own file. A conflicting revision, wrong trip, missing timestamp or unavailable connector triggers bounded retries and then stops the run. The watch retains the last valid state. Sprite mode never falls back to the offline dataset.

## Run the connector version

This requires your own Fly organization and permission to create Sprites and a custom connector. Check your available credit and pricing first. Use an empty, isolated environment. The example uses the personal organization, two new names and a unique reader label. If any is already in use, stop before provisioning.

1. Create a private reader and a separate desk. Set spending limits before running commands. The desk receives the synthetic records. Only the reader receives the decision code.

```sh
fly auth whoami
fly billing -o personal
fly sprites create connection-guardian -o personal --max-cpus 1 --max-ram-gb 1 --idle-timeout 45s --no-start --skip-console
fly sprites spend-limit set connection-guardian 0.20 -o personal
fly sprites create guardian-board -o personal --max-cpus 1 --max-ram-gb 1 --idle-timeout 45s --no-start --skip-console
fly sprites spend-limit set guardian-board 0.10 -o personal
tar -cf - board.py board.json | fly sprites exec -s guardian-board -o personal --stdin --timeout 30s -- tar -xf -
tar -cf - guardian.py | fly sprites exec -s connection-guardian -o personal --stdin --timeout 30s -- tar -xf -
python3 connect.py
```

2. From the operator computer, `connect.py` creates the [custom connector](https://docs.fly.io/sprites/api/2026-12-01/connectors/create-a-custom-api-connector) once. It gives Fly a fresh random credential over standard input and the desk only its verifier. The gateway injects authorization for six exact read paths under `/updates/` and the `guardian-reader` label. The reader uses [connector discovery](https://docs.fly.io/sprites/sprites-2/connectors). It never sees the credential or the provider origin.

3. Start the provider in a dedicated terminal. In another terminal make its HTTPS route reachable by the gateway for this run only. The desk enforces its own authorization. Other paths and writes are unsupported. Keep the reader private.

```sh
# Terminal A
fly sprites exec -s guardian-board -o personal --no-stdin --timeout 180s -- python3 board.py
```

```sh
# Terminal B, from the project directory with the virtual environment active
fly sprites config update guardian-board -o personal --url-auth public
fly sprites exec -s connection-guardian -o personal --no-stdin --timeout 100s -- python3 guardian.py --source sprite --db trip.sqlite --interval 6 | python3 display.py --record demo.mp4
```

Open the local monitor while it runs. The optional recorder captures the dashboard framebuffer in real time, with no other apps or terminal windows in the video. Omit `--record demo.mp4` if FFmpeg is unavailable. Readings are accelerated and the UTC timestamp records when the agent checked the desk.

4. Restore the desk's private route and stop both Sprites even if a command fails. Verify resource costs and remove demo resources from your Fly account when you no longer need them.

```sh
fly sprites config update guardian-board -o personal --url-auth sprite
fly sprites stop guardian-board -o personal
fly sprites stop connection-guardian -o personal
```

## Verify the boundary

An unauthenticated request to the desk must return 401. An unlisted path through the gateway must return 403. The approved first path must return 200. Only six reads are needed for the illustrated sequence. No model key, passenger data or other service account is required.
