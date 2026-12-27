"""Docker health check. Read-only by design.

Exit code 0 when FHEM knows the sigduino device and the MQTT broker accepts
TCP connections, otherwise 1.

This script runs every 30 seconds next to the real service. It must never
publish to MQTT and never change FHEM: anything it announces overwrites the
state of the running service for every subscriber. An earlier version built a
complete Rollershutter object, which published "stopped" and 0 % on every run.
"""
import os
import socket
import sys

import fhem

DEVICE = "sigduino"
TIMEOUT = 5  # seconds


def sigduino_known(host, port):
    """True when FHEM returns readings for the sigduino device."""
    reading = fhem.Fhem(host, protocol="http", port=port).get_device_reading(DEVICE)
    return len(reading) > 0


def broker_reachable(host, port):
    """True when the MQTT broker accepts a TCP connection. Sends nothing."""
    with socket.create_connection((host, port), timeout=TIMEOUT):
        return True


def check():
    fhem_host = os.getenv("FHEM_HOST", "minicul-raspi")
    fhem_port = int(os.getenv("FHEM_PORT", 8083))
    mqtt_host = os.getenv("MQTT_HOST", "t20")
    mqtt_port = int(os.getenv("MQTT_PORT", 1883))
    try:
        if not sigduino_known(fhem_host, fhem_port):
            print("unhealthy: FHEM has no readings for " + DEVICE)
            return False
        broker_reachable(mqtt_host, mqtt_port)
    except Exception as error:  # any failure means unhealthy, never a crash
        print("unhealthy: " + repr(error))
        return False
    print("healthy")
    return True


if __name__ == "__main__":
    sys.exit(0 if check() else 1)
