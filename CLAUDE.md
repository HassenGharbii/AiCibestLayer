# CDGX AI server — project context and handoff

Owner: Hassene Gharbi (Waycon). Repo branch: `development`. Remote: github.com/HassenGharbii/AiCibestLayer.
Messages to the boss/colleagues are written in short, simple French. The Milestone UI is in French.

## What the boss asked for (4 items)
1. Get "poignée d'alarme" and "bouton d'appel" from the train and have the AI server pass them to Milestone. **(built, see below)**
2. Crowd-movement detection (abnormal group speed, from tx2 tracking). Not started.
3. Abandoned object: the *camera* analyses; our server only provides the trigger "train stopped in station" (`in_station`), after a delay (default 3 min, editable from the dashboard), then an analysis duration per camera. Not started in the repo (an earlier attempt was discarded, nothing to recover).
4. Equipment and train-state history saved in the DB and shown with a time filter. DB + API done; **no React screen yet**.

Decisions: see `.claude` memory notes if present. ~300 cameras exist; the client wants a global approach, not a list of RTSP URLs (user said to ignore for now). Do not build a YOLOX abandoned-object detector.
Colleague on the Milestone side: Oumarou ABDOULAYE DANDI.

## Item 1: state
Code is in `bridge/mqtt-service/app.py` (+ `init.sql`, `docker-compose.yml`, `.env.example`). `alarms-milestone.patch` carries those 4 files. Not committed yet.
- Subscribes `train/+/event/#` and `train/+/health/#` (env `MQTT_TOPICS`).
- Alarm payload (verified on the real MDR-6): `alarm_type` KSA = alarm handle, BA = call button; `alarm_state`, `vehicle_zone` (Ve1, Viu, Vc1, Vc2, Vi2, Ve2), `alarm_source_id` (Ve1Sai1, ViuSai1…), `tcms_signal_name`, `timestamp_utc`.
- Stored in `tcms_alarms` (+ columns `category`, `milestone_status`, `event_time`); door/health transitions in `equipment_history`.
- Forwarded to Milestone as a Generic Event over TCP, one line per event ending CR+LF, default text `{category};{train_id};{zone};{source_id};{state}`, e.g. `ALARM_HANDLE;NVR;Ve1;Ve1Sai1;ON` / `CALL_BUTTON;NVR;Viu;ViuSai1;OFF`. Env: `MILESTONE_HOST` (empty = disabled), `MILESTONE_PORT` (1234), `MILESTONE_SEND_OFF`, `MILESTONE_EVENT_TEMPLATE`.
- History API (port 8001): `/alarms`, `/equipment`, `/history`, with `from`, `to`, `limit` (and `category` / `equipment`). `milestone_status` is sent / failed: … / disabled / skipped.
- Tools: `bridge/milestone_send_test.ps1` (sends the 4 lines to a Milestone host), `bridge/mqtt_sniff.py/.ps1` (log MQTT).

## Milestone (done on the real server, 2026-12-11)
Server `vmvidprdfrcmgmt`, IP **192.168.254.197**, Event Server on the same machine. Configured:
- Outils → Options → Événements génériques → source "Compatible": Activé, port 1234, TCP et UDP, séparateur `13,10`, adresses IPv4 autorisées (the Jetson IP must be listed).
- Règles et événements → Événements génériques: `ALARM_HANDLE` and `CALL_BUTTON`, type Rechercher, expression **in double quotes**: `"ALARM_HANDLE"`, `"CALL_BUTTON"`.
- Alarmes → Définitions d'alarme: "Poignée d'alarme" and "Bouton d'appel", trigger = Événements externes → the generic event.
- Local test on the server with a PowerShell TcpClient to 127.0.0.1:1234 works: both alarms appear in the Smart Client. Windows firewall rule "Milestone Generic Events TCP 1234" exists (inbound, any profile). Port listens on 0.0.0.0.
- Existing definitions "409-Objet Delaisse", "Test alarme …" etc. exist (camera-side alarms; relevant to item 3).

## BLOCKER (as of 2026-12-16)
The Jetson (**10.136.115.100**, gateway 10.136.115.151, interface eth2) cannot open TCP to 192.168.254.197:1234 — `nc -zv -w 5` times out; ping works (ttl 124); TCP 3389 also times out. Port is open on the server itself. So a network firewall between 10.136.115.x and 192.168.254.x drops TCP. Oumarou was asked to open TCP 1234 from 10.136.115.100 to 192.168.254.197; still timing out at last test. Not yet proven whether the packets reach the server (watch with a loop of `Get-NetTCPConnection -LocalPort 1234` on the server while running `nc` on the Jetson).
Proof that the Jetson side works without Milestone: set `MILESTONE_HOST=127.0.0.1`, run `nc -lk 1234`, tick the simulator alarms; expect the 4 lines and `milestone_status: sent`. Not yet done on the Jetson.

## Deploying to the Jetson (no internet there)
Copy files / apply `alarms-milestone.patch` by hand. `docker compose up -d --build mqtt-service` (pip layer is cached). If the build needs the network, add `docker-compose.override.yml` mounting `./bridge/mqtt-service/app.py:/app/app.py:ro` and `init.sql` to `/app/`, then `docker compose up -d --no-build mqtt-service`. Schema in `init.sql` is applied by the service at startup. `.env`: `MILESTONE_HOST=192.168.254.197`, `MILESTONE_PORT=1234`.
Test: simulator tick `Sai_IVe1SaiHandle1` and `Iph_IViuSai1Pushbutton` (5 s, then untick); `docker logs mqtt_bridge_service` shows `Milestone event sent: …`; `curl -s "http://localhost:8001/alarms?limit=4"`.

## Pre-production packaging (written 2026-12-16, NOT yet built or tested)
- tx2 (line crossing, deployed and working on the Jetson outside Docker) now has `tx2/Dockerfile` (base `nvcr.io/nvidia/l4t-pytorch:r32.6.1-pth1.9-py3`, `runtime: nvidia`, weights baked in). Compose runs db + tx2 + mqtt-service.
- tx2 now reloads instances (cameras/lines) from its DB at startup, deletes them from the DB on DELETE, retries RTSP every 10 s; `/api/health`.
- tx2 web page (`frontend/`) rewritten in French: header shows train / Jetson hostname / IP / version (`GET /api/system`), camera cards, add/edit dialog (test camera → draw line → save), edit via `PUT /api/instances/{id}`. Checked only against a fake API in headless Edge.
- `TRAIN_ID` env in mqtt-service replaces the MDR-6 topic id (`NVR`, same on every train).
- `deploy/build-images.sh <ver>` (machine with internet) → `deploy/dist/cdgx-<ver>.tar.gz`; on the Jetson `sudo ./install.sh` → `/opt/cdgx`, then `check.sh`.
- Camera / Jetson health is supervised by the separate Dashboard-CDGX (Cibest) project (`../Dashboard-CDGX`), which calls tx2 :8000 and mqtt-service :8001 `/state`.
- Docs (French): `docs/Plan_de_deploiement_IA_CDGX.pdf`, `docs/Architecture_IA_CDGX.pdf` (sources: the .html next to them; PDF via headless Edge).

## Technical facts
- The MDR-6 MQTT broker (10.136.115.96:8883, TLS, user ia_server) is reachable only from the Jetson, not from dev PCs.
- Upstream bugs: `train_state` JSON missing closing quote (auto-repaired); payload `timestamp_utc` ~66 min behind the Jetson clock (history uses `received_at`; `event_time` keeps the payload time).
- No door-state topic exists. Accepted proxy: train stopped in station.
- Stack: mqtt-service = FastAPI + paho-mqtt 1.6.1 + psycopg2, Docker host networking, Postgres 16. Dockerfile uses python:3.11-slim-bullseye on purpose (old Jetson kernel / Docker 20.10.7, clone3 issue). tx2 = FastAPI on JetPack 4.6 / Python 3.6, YOLOX-Nano, runs on bare metal.
- Tested only with stubs/local fake Milestone: alarm classification, Milestone send (also when Milestone is down: recorded as `failed`, MQTT thread not blocked), history filters. Not tested: real Postgres migration, real Jetson deployment.

## Open questions for Oumarou
Network opening (above); what Milestone should do with the alarms; whether OFF messages should be sent (each OFF currently matches the same expression and may raise a second alarm: set `MILESTONE_SEND_OFF=false` to stop that); how camera analysis is started/stopped for item 3; whether crowd/abandoned alerts must also go to Milestone.
