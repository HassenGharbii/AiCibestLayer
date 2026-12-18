"""MQTT bridge + persistence service.

Subscribes to the real MDR-6's MQTT broker as the "ia_server" account
(per CDGX-VIDEO-GRP-SFD-INT-XX-XX-Interface_IX_avec_le_serveur_IA_rev02.docx
section 7), keeps a live merged train state, persists every update to
Postgres, triggers tx2's passenger counting start/stop per FR-001
(in_station && cab_active), and exposes everything over HTTP for the
Dashboard-CDGX frontend to consume directly.

Known upstream bug (MDR-6/NVR publisher): train_state's last string field
is missing its closing quote before the final '}'. Auto-repaired as a
fallback after a normal parse fails.
"""

import json
import logging
import os
import socket
import ssl
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Optional

import paho.mqtt.client as mqtt
import psycopg2
import psycopg2.extras
import requests
from fastapi import FastAPI, Query
from fastapi.middleware.cors import CORSMiddleware

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("mqtt-service")

# --- MQTT broker (the real MDR-6) ------------------------------------------
MQTT_HOST = os.environ.get("MQTT_HOST", "10.136.115.96")
MQTT_PORT = int(os.environ.get("MQTT_PORT", "8883"))
MQTT_USERNAME = os.environ.get("MQTT_USERNAME", "ia_server")
MQTT_PASSWORD = os.environ.get("MQTT_PASSWORD", "ia_server")
MQTT_CAFILE = os.environ.get("MQTT_CAFILE", "")
MQTT_INSECURE = os.environ.get("MQTT_INSECURE", "true").lower() == "true"
# Comma-separated. The health topic is separate from the event tree.
MQTT_TOPICS = [
    t.strip()
    for t in (os.environ.get("MQTT_TOPIC") or "train/+/event/#,train/+/health/#").split(",")
    if t.strip()
]


# Name of THIS train, set per Jetson. The MDR-6 publishes under its own id
# (train/NVR/...), which can be the same on every train; when TRAIN_ID is set
# it replaces that id everywhere (database, Milestone message, /state).
TRAIN_ID = (os.environ.get("TRAIN_ID") or "").strip()


def _env_set(name, default):
    return {v.strip().upper() for v in (os.environ.get(name) or default).split(",") if v.strip()}


# --- Alarm classification + Milestone ---------------------------------------
# alarm_type values seen on the real MDR-6 (verified with the simulator):
#   KSA = poignee d'alarme (Sai_I<car>SaiHandle<n>)
#   BA  = bouton d'appel   (Iph_I<car>Sai<n>Pushbutton)
ALARM_HANDLE_TYPES = _env_set("ALARM_HANDLE_TYPES", "KSA")
CALL_BUTTON_TYPES = _env_set("CALL_BUTTON_TYPES", "BA")

# Milestone XProtect "Generic Event" data source (TCP). Empty host = disabled.
MILESTONE_HOST = os.environ.get("MILESTONE_HOST", "")
MILESTONE_PORT = int(os.environ.get("MILESTONE_PORT") or "1234")
MILESTONE_TIMEOUT_SECONDS = float(os.environ.get("MILESTONE_TIMEOUT_SECONDS") or "3")
MILESTONE_SEND_OFF = (os.environ.get("MILESTONE_SEND_OFF") or "true").lower() == "true"
# Fields: category, train_id, zone, source_id, signal, state (ON/OFF), timestamp
MILESTONE_EVENT_TEMPLATE = (
    os.environ.get("MILESTONE_EVENT_TEMPLATE") or "{category};{train_id};{zone};{source_id};{state}"
)

# How alarms reach Milestone:
#   tcp  = Generic Event over TCP (MILESTONE_HOST / MILESTONE_PORT), the default.
#   rest = XProtect API Gateway over HTTPS (port 443): POST /api/rest/v1/events
#          of a *user-defined event*, for networks where the TCP port is blocked.
MILESTONE_MODE = (os.environ.get("MILESTONE_MODE") or "tcp").strip().lower()
MILESTONE_API_URL = (os.environ.get("MILESTONE_API_URL") or "").strip().rstrip("/")
MILESTONE_API_USER = os.environ.get("MILESTONE_API_USER", "")
MILESTONE_API_PASSWORD = os.environ.get("MILESTONE_API_PASSWORD", "")
# GUIDs of the user-defined events (GET /api/rest/v1/eventTypes, generatorSubtype UserDefined).
MILESTONE_EVENT_IDS = {
    "ALARM_HANDLE": (os.environ.get("MILESTONE_EVENT_ID_ALARM_HANDLE") or "").strip(),
    "CALL_BUTTON": (os.environ.get("MILESTONE_EVENT_ID_CALL_BUTTON") or "").strip(),
}
# The XProtect server usually has a self-signed certificate.
MILESTONE_VERIFY_TLS = (os.environ.get("MILESTONE_VERIFY_TLS") or "false").lower() == "true"

# --- Doors --------------------------------------------------------------------
# The door topic/payload is not confirmed yet. Any of these topic kinds are
# treated as door messages; anything else lands in state["unhandled"] so the
# real topic can be found with `curl localhost:8001/state`.
DOOR_KINDS = {k.lower() for k in _env_set("DOOR_TOPIC_KINDS", "doors,door,door_state")}
DOOR_BOOL_FIELDS = ("doors_open", "door_open", "any_door_open", "all_doors_open", "open")
DOOR_TEXT_FIELDS = ("state", "door_state", "doors_state", "status")

# --- tx2 (passenger counting) ----------------------------------------------
TX2_URL = os.environ.get("TX2_URL", "http://localhost:8000").rstrip("/")
INSTANCE_SYNC_INTERVAL_SECONDS = 15.0  # catches instances created mid-session

# --- Postgres ----------------------------------------------------------------
PG_HOST = os.environ.get("POSTGRES_HOST", "db")
PG_PORT = os.environ.get("POSTGRES_PORT", "5432")
PG_DB = os.environ.get("POSTGRES_DB", "mqtt_bridge")
PG_USER = os.environ.get("POSTGRES_USER", "mqtt_bridge")
PG_PASSWORD = os.environ.get("POSTGRES_PASSWORD", "mqtt_bridge")

HISTORY_SAVE_INTERVAL_SECONDS = 2.0
HEALTH_SAVE_INTERVAL_SECONDS = 60.0
MAX_QUERY_ROWS = 5000

state_lock = threading.Lock()
state = {}
last_trigger = {"value": None}
last_history_save = {"value": 0.0}
last_health_save = {"value": 0.0}
last_doors = {"value": None}


# --- Postgres helpers --------------------------------------------------------

def connect_with_retry():
    while True:
        try:
            conn = psycopg2.connect(
                host=PG_HOST, port=PG_PORT, dbname=PG_DB, user=PG_USER, password=PG_PASSWORD
            )
            conn.autocommit = True
            log.info("Connected to Postgres")
            return conn
        except Exception as exc:
            log.warning("Postgres connection failed (%s), retrying in 5s...", exc)
            time.sleep(5)


_conn = None
_conn_lock = threading.Lock()


@contextmanager
def db_cursor():
    global _conn
    with _conn_lock:
        if _conn is None or _conn.closed:
            _conn = connect_with_retry()
        try:
            cur = _conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
            yield cur
            cur.close()
        except psycopg2.OperationalError:
            log.warning("Postgres connection lost, will reconnect")
            _conn = None
            raise


def init_db():
    schema = open(os.path.join(os.path.dirname(__file__), "init.sql")).read()
    with db_cursor() as cur:
        cur.execute(schema)
    log.info("Schema ready")


def save_train_state(train_id):
    with state_lock:
        ts = state.get("train_state", {})
        pos = state.get("position", {})
        topo = state.get("topology", {})
        counting_active = state.get("counting_active")
    try:
        with db_cursor() as cur:
            cur.execute(
                """
                INSERT INTO train_state_history
                    (train_id, lat, lon, speed_kmh, in_station, cab_active,
                     active_cab_id, station_label, destination_label, trip_id, counting_active)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    train_id,
                    pos.get("latitude"),
                    pos.get("longitude"),
                    ts.get("speed_kmh"),
                    ts.get("in_station"),
                    ts.get("cab_active"),
                    ts.get("active_cab_id"),
                    topo.get("stop_label"),
                    topo.get("destination_label"),
                    topo.get("trip_id"),
                    counting_active,
                ),
            )
    except Exception as exc:
        log.warning("Failed to save train state history: %s", exc)


def _parse_payload_time(value):
    """The payload's own clock (timestamp_utc) — kept separately from
    received_at because the two clocks can be offset."""
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def save_alarm(train_id, payload, category):
    """Returns the new row id, or None if the insert failed."""
    try:
        with db_cursor() as cur:
            cur.execute(
                """
                INSERT INTO tcms_alarms
                    (train_id, alarm_source_id, alarm_type, alarm_state,
                     tcms_signal_name, vehicle_zone, raw, category, event_time)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id
                """,
                (
                    train_id,
                    payload.get("alarm_source_id"),
                    payload.get("alarm_type"),
                    payload.get("alarm_state"),
                    payload.get("tcms_signal_name"),
                    payload.get("vehicle_zone"),
                    psycopg2.extras.Json(payload),
                    category,
                    _parse_payload_time(payload.get("timestamp_utc")),
                ),
            )
            return cur.fetchone()["id"]
    except Exception as exc:
        log.warning("Failed to save alarm: %s", exc)
        return None


def set_alarm_milestone_status(alarm_id, status):
    if alarm_id is None:
        return
    try:
        with db_cursor() as cur:
            cur.execute("UPDATE tcms_alarms SET milestone_status = %s WHERE id = %s", (status, alarm_id))
    except Exception as exc:
        log.warning("Failed to update milestone status for alarm %s: %s", alarm_id, exc)


def save_equipment(train_id, equipment, equipment_state, details):
    try:
        with db_cursor() as cur:
            cur.execute(
                """
                INSERT INTO equipment_history (train_id, equipment, state, details)
                VALUES (%s, %s, %s, %s)
                """,
                (train_id, equipment, equipment_state, psycopg2.extras.Json(details)),
            )
    except Exception as exc:
        log.warning("Failed to save equipment history: %s", exc)


# --- Alarm handle / call button -> Milestone ---------------------------------

def classify_alarm(payload):
    alarm_type = str(payload.get("alarm_type") or "").upper()
    if alarm_type in ALARM_HANDLE_TYPES:
        return "ALARM_HANDLE"
    if alarm_type in CALL_BUTTON_TYPES:
        return "CALL_BUTTON"
    return None


def format_milestone_event(category, train_id, payload):
    return MILESTONE_EVENT_TEMPLATE.format(
        category=category,
        train_id=train_id,
        zone=payload.get("vehicle_zone") or "",
        source_id=payload.get("alarm_source_id") or "",
        signal=payload.get("tcms_signal_name") or "",
        state="ON" if payload.get("alarm_state") else "OFF",
        timestamp=payload.get("timestamp_utc") or "",
    )


def send_milestone_event(text):
    with socket.create_connection((MILESTONE_HOST, MILESTONE_PORT), timeout=MILESTONE_TIMEOUT_SECONDS) as sock:
        sock.sendall((text + "\r\n").encode("utf-8"))


# --- Milestone over REST (API Gateway) ------------------------------------------
_token = {"value": None, "expires_at": 0.0}
_token_lock = threading.Lock()

if MILESTONE_MODE == "rest" and not MILESTONE_VERIFY_TLS:
    import urllib3
    urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)


def milestone_enabled():
    if MILESTONE_MODE == "rest":
        return bool(MILESTONE_API_URL and MILESTONE_API_USER)
    return bool(MILESTONE_HOST)


def get_milestone_token(force=False):
    """Bearer token for a Milestone basic user; cached until shortly before it expires."""
    with _token_lock:
        if not force and _token["value"] and time.time() < _token["expires_at"] - 60:
            return _token["value"]
        resp = requests.post(
            MILESTONE_API_URL + "/API/IDP/connect/token",
            data={
                "grant_type": "password",
                "client_id": "GrantValidatorClient",
                "username": MILESTONE_API_USER,
                "password": MILESTONE_API_PASSWORD,
            },
            timeout=MILESTONE_TIMEOUT_SECONDS,
            verify=MILESTONE_VERIFY_TLS,
        )
        resp.raise_for_status()
        body = resp.json()
        _token["value"] = body["access_token"]
        _token["expires_at"] = time.time() + float(body.get("expires_in") or 3600)
        return _token["value"]


def send_milestone_rest_event(category, tag):
    """Trigger the user-defined event of this category. A user-defined event has
    no data, so train / zone / alarm source travel in `tag`."""
    event_id = MILESTONE_EVENT_IDS.get(category)
    if not event_id:
        raise ValueError("no Milestone event id set for %s" % category)
    body = {"type": event_id, "source": None, "datatype": "none", "tag": tag}
    for attempt in (1, 2):
        resp = requests.post(
            MILESTONE_API_URL + "/api/rest/v1/events",
            json=body,
            headers={"Authorization": "Bearer " + get_milestone_token(force=(attempt == 2))},
            timeout=MILESTONE_TIMEOUT_SECONDS,
            verify=MILESTONE_VERIFY_TLS,
        )
        if resp.status_code == 401 and attempt == 1:
            continue  # token expired or revoked: log in again once
        resp.raise_for_status()
        return


def forward_alarm_to_milestone(alarm_id, category, train_id, payload):
    """Runs on its own thread: a slow/unreachable Milestone must never stall
    MQTT message handling."""
    if not milestone_enabled():
        set_alarm_milestone_status(alarm_id, "disabled")
        return
    # A user-defined event cannot say "cleared": sending OFF would raise a second alarm.
    if not payload.get("alarm_state") and (MILESTONE_MODE == "rest" or not MILESTONE_SEND_OFF):
        set_alarm_milestone_status(alarm_id, "skipped")
        return
    try:
        text = format_milestone_event(category, train_id, payload)
        if MILESTONE_MODE == "rest":
            send_milestone_rest_event(category, text)
        else:
            send_milestone_event(text)
        log.info("Milestone event sent (%s): %s", MILESTONE_MODE, text)
        set_alarm_milestone_status(alarm_id, "sent")
    except Exception as exc:  # noqa: BLE001 - any failure is recorded, not raised
        log.warning("Milestone event failed: %s", exc)
        set_alarm_milestone_status(alarm_id, "failed: %s" % str(exc)[:200])


def handle_alarm(train_id, payload):
    category = classify_alarm(payload)
    source_id = payload.get("alarm_source_id") or payload.get("tcms_signal_name")
    with state_lock:
        active = state.setdefault("active_alarms", {})
        if payload.get("alarm_state"):
            active[source_id] = payload
        else:
            active.pop(source_id, None)

    log.info(
        "TCMS ALARM: %s (%s) on %s = %s",
        payload.get("alarm_type"), category or "other", payload.get("vehicle_zone"), payload.get("alarm_state"),
    )
    alarm_id = save_alarm(train_id, payload, category)
    if category:
        threading.Thread(
            target=forward_alarm_to_milestone, args=(alarm_id, category, train_id, payload), daemon=True
        ).start()


# --- Doors / equipment health --------------------------------------------------

def parse_doors_open(payload):
    """True/False, or None if the payload isn't understood (shape unconfirmed)."""
    if not isinstance(payload, dict):
        return None
    for key in DOOR_BOOL_FIELDS:
        if isinstance(payload.get(key), bool):
            return payload[key]
    for key in DOOR_TEXT_FIELDS:
        value = payload.get(key)
        if isinstance(value, str):
            lowered = value.strip().lower()
            if lowered in ("open", "opened", "opening"):
                return True
            if lowered in ("closed", "close", "closing"):
                return False
    return None


def push_door_state_to_tx2(train_id, doors_open):
    payload = {
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "doors_open": doors_open,
        "train_id": train_id,
    }
    try:
        requests.post(TX2_URL + "/api/door-state", json=payload, timeout=5)
    except requests.RequestException as exc:
        log.warning("tx2 door-state push failed: %s", exc)


def handle_doors(train_id, payload):
    doors_open = parse_doors_open(payload)
    with state_lock:
        state["doors"] = payload
    if doors_open is None:
        log.warning("Door message not understood (set DOOR_TOPIC_KINDS / adjust parser): %s", str(payload)[:200])
        return
    with state_lock:
        state["doors_open"] = doors_open
    if doors_open == last_doors["value"]:
        return
    last_doors["value"] = doors_open
    log.info("Doors %s", "OPEN" if doors_open else "CLOSED")
    save_equipment(train_id, "doors", "open" if doors_open else "closed", payload)
    push_door_state_to_tx2(train_id, doors_open)


def handle_health(train_id, payload):
    with state_lock:
        state["mdr6_health"] = payload
    now = time.time()
    if now - last_health_save["value"] < HEALTH_SAVE_INTERVAL_SECONDS:
        return
    last_health_save["value"] = now
    status = None
    if isinstance(payload, dict):
        status = payload.get("status") or payload.get("state")
    save_equipment(train_id, "mdr6", None if status is None else str(status), payload)


def note_unhandled(kind, raw):
    """Remember topics we don't process so the real ones (doors?) can be
    discovered from /state without a separate MQTT client."""
    with state_lock:
        entry = state.setdefault("unhandled", {}).setdefault(kind, {"count": 0})
        entry["count"] += 1
        entry["last_payload"] = raw[:500]


# --- tx2 integration ----------------------------------------------------------
# Applies to ALL of tx2's instances (cameras/lines), not a single hardcoded
# one — so instances created later (via tx2's own UI) get picked up
# automatically, both immediately on the next train-state change and via
# the periodic sync below (for ones created while the state hasn't changed).

def get_tx2_instances():
    try:
        resp = requests.get(TX2_URL + "/api/instances", timeout=5)
        resp.raise_for_status()
        return resp.json()
    except requests.RequestException as exc:
        log.warning("Failed to fetch tx2 instances: %s", exc)
        return []


def sync_all_instances(active):
    instances = get_tx2_instances()
    action = "start" if active else "stop"
    for inst in instances:
        if bool(inst.get("counting")) == active:
            continue  # already in the desired state, skip
        inst_id = inst.get("id")
        url = TX2_URL + "/api/instances/" + inst_id + "/" + action
        try:
            resp = requests.post(url, timeout=5)
            resp.raise_for_status()
            log.info("tx2 instance %s: %s (active=%s)", inst_id, action.upper(), active)
        except requests.RequestException as exc:
            body = getattr(exc.response, "text", "")
            log.warning("tx2 trigger call failed for instance %s: %s %s", inst_id, exc, body[:200])


def periodic_instance_sync_loop():
    while True:
        time.sleep(INSTANCE_SYNC_INTERVAL_SECONDS)
        with state_lock:
            active = state.get("counting_active")
        if active is not None:
            sync_all_instances(active)


def push_train_state_to_tx2():
    with state_lock:
        ts = state.get("train_state", {})
        pos = state.get("position", {})
        topo = state.get("topology", {})
    payload = {
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "lat": pos.get("latitude"),
        "lon": pos.get("longitude"),
        "speed_kmh": ts.get("speed_kmh"),
        "in_station": ts.get("in_station"),
        "cab_active": ts.get("cab_active"),
        "active_cab_id": ts.get("active_cab_id"),
        "station_label": topo.get("stop_label"),
        "destination_label": topo.get("destination_label"),
        "trip_id": topo.get("trip_id"),
    }
    try:
        requests.post(TX2_URL + "/api/train-state", json=payload, timeout=5)
    except requests.RequestException as exc:
        log.warning("tx2 train-state push failed: %s", exc)


# --- MQTT message handling ----------------------------------------------------

def try_repair_missing_quote(payload_raw):
    if payload_raw.endswith("}") and not payload_raw.endswith('"}'):
        repaired = payload_raw[:-1] + '"}'
        try:
            return json.loads(repaired)
        except ValueError:
            return None
    return None


def update_trigger_and_persist(train_id):
    with state_lock:
        ts = state.get("train_state", {})
        active = bool(ts.get("in_station")) and bool(ts.get("cab_active"))
        state["counting_active"] = active

    if active != last_trigger["value"]:
        last_trigger["value"] = active
        sync_all_instances(active)

    now = time.time()
    if now - last_history_save["value"] >= HISTORY_SAVE_INTERVAL_SECONDS:
        last_history_save["value"] = now
        save_train_state(train_id)
        push_train_state_to_tx2()


def on_connect(client, userdata, flags, rc):
    if rc != 0:
        log.error("MQTT connect failed, rc=%s", rc)
        return
    log.info("Connected to broker %s:%s", MQTT_HOST, MQTT_PORT)
    client.subscribe([(topic, 1) for topic in MQTT_TOPICS])


def on_disconnect(client, userdata, rc):
    log.warning("Disconnected from broker (rc=%s), paho will auto-reconnect", rc)


def on_message(client, userdata, msg):
    topic = msg.topic
    raw = msg.payload.decode("utf-8", errors="replace")

    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        payload = try_repair_missing_quote(raw)
        if payload is None:
            log.warning("Unparseable payload on %s: %s", topic, raw[:200])
            return
        log.info("Auto-repaired malformed JSON on %s", topic)

    parts = topic.split("/")
    if len(parts) < 3 or parts[0] != "train":
        return
    train_id = TRAIN_ID or parts[1]
    kind = "/".join(parts[2:])
    if kind.startswith("event/"):
        kind = kind[len("event/"):]

    with state_lock:
        state["train_id"] = train_id
        state["mqtt_train_id"] = parts[1]

    if kind == "topology":
        with state_lock:
            state["topology"] = payload
    elif kind == "train_state":
        with state_lock:
            state["train_state"] = payload
        update_trigger_and_persist(train_id)
    elif kind == "position":
        with state_lock:
            state["position"] = payload
    elif kind == "clock":
        with state_lock:
            state["clock"] = payload
    elif kind == "alarm":
        handle_alarm(train_id, payload)
    elif kind.lower() in DOOR_KINDS:
        handle_doors(train_id, payload)
    elif topic.endswith("/health/mdr6"):
        handle_health(train_id, payload)
    else:
        note_unhandled(kind, raw)


def start_mqtt_client():
    client = mqtt.Client()
    client.username_pw_set(MQTT_USERNAME, MQTT_PASSWORD)
    if MQTT_INSECURE:
        client.tls_set(cert_reqs=ssl.CERT_NONE)
        client.tls_insecure_set(True)
    elif MQTT_CAFILE:
        client.tls_set(ca_certs=MQTT_CAFILE)
    else:
        client.tls_set()

    client.on_connect = on_connect
    client.on_disconnect = on_disconnect
    client.on_message = on_message

    # connect_async + loop_start: the actual connection attempt happens on
    # the background network thread and paho retries automatically on
    # failure/disconnect. A plain connect() is blocking and raises on
    # failure, which would crash the whole FastAPI app (including /state,
    # /history, /alarms) if the broker is briefly unreachable at startup.
    client.reconnect_delay_set(min_delay=1, max_delay=30)
    client.connect_async(MQTT_HOST, MQTT_PORT, keepalive=30)
    client.loop_start()
    return client


# --- FastAPI -------------------------------------------------------------------

app = FastAPI(title="MQTT Bridge Service")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])


@app.on_event("startup")
def startup():
    init_db()
    start_mqtt_client()
    t = threading.Thread(target=periodic_instance_sync_loop, daemon=True)
    t.start()


@app.get("/state")
def get_state():
    with state_lock:
        return dict(state)


def query_history(table, limit, from_, to, extra=None):
    """Newest-first rows of `table` filtered on received_at (from/to are
    inclusive) plus optional extra {column: value} equality filters."""
    clauses, params = [], []
    if from_ is not None:
        clauses.append("received_at >= %s")
        params.append(from_)
    if to is not None:
        clauses.append("received_at <= %s")
        params.append(to)
    for column, value in (extra or {}).items():
        if value is not None:
            clauses.append(column + " = %s")
            params.append(value)
    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    params.append(max(1, min(limit, MAX_QUERY_ROWS)))
    with db_cursor() as cur:
        cur.execute("SELECT * FROM " + table + " " + where + " ORDER BY received_at DESC LIMIT %s", params)
        return cur.fetchall()


@app.get("/history")
def get_history(
    limit: int = 100,
    from_: Optional[datetime] = Query(None, alias="from"),
    to: Optional[datetime] = None,
):
    return query_history("train_state_history", limit, from_, to)


@app.get("/alarms")
def get_alarms(
    limit: int = 100,
    from_: Optional[datetime] = Query(None, alias="from"),
    to: Optional[datetime] = None,
    category: Optional[str] = None,
):
    return query_history("tcms_alarms", limit, from_, to, {"category": category})


@app.get("/equipment")
def get_equipment(
    limit: int = 100,
    from_: Optional[datetime] = Query(None, alias="from"),
    to: Optional[datetime] = None,
    equipment: Optional[str] = None,
):
    return query_history("equipment_history", limit, from_, to, {"equipment": equipment})


@app.get("/health")
def get_health():
    with state_lock:
        has_data = bool(state)
    instances = get_tx2_instances()
    return {
        "status": "ok",
        "mqtt_connected": has_data,
        "tx2_instances_count": len(instances),
        "tx2_instances": [i.get("id") for i in instances],
    }


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=8001)
