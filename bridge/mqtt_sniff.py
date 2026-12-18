"""Logs every MQTT message from the MDR-6 broker to the console and to
mqtt_capture.log (next to where you run it), so the real topics/payloads for
doors, alarm handle, call button, health, etc. can be inspected.

Usage:
    pip install paho-mqtt==1.6.1
    python bridge/mqtt_sniff.py [--host 10.136.115.96] [--port 8883] [--topic "#"]

If the broker refuses "#" (ACL), retry with --topic "train/#".
"""

import argparse
import ssl
import time

import paho.mqtt.client as mqtt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="10.136.115.96")
    parser.add_argument("--port", type=int, default=8883)
    parser.add_argument("--username", default="ia_server")
    parser.add_argument("--password", default="ia_server")
    parser.add_argument("--topic", default="#")
    parser.add_argument("--out", default="mqtt_capture.log")
    args = parser.parse_args()

    log = open(args.out, "a", encoding="utf-8")

    def on_connect(client, userdata, flags, rc):
        print(f"connected rc={rc} (0 = ok)")
        client.subscribe(args.topic, qos=1)

    def on_message(client, userdata, msg):
        line = f"{time.strftime('%H:%M:%S')} {msg.topic} {msg.payload.decode('utf-8', 'replace')}"
        print(line)
        log.write(line + "\n")
        log.flush()

    client = mqtt.Client()
    client.username_pw_set(args.username, args.password)
    client.tls_set(cert_reqs=ssl.CERT_NONE)
    client.tls_insecure_set(True)
    client.on_connect = on_connect
    client.on_message = on_message
    client.connect(args.host, args.port, keepalive=30)
    print(f"Logging to {args.out}. Ctrl+C to stop.")
    try:
        client.loop_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
