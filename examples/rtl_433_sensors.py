#!/usr/bin/env python3

"""Keep a list of the received sensors and report new and missing ones."""

# Pipe the JSON output of rtl_433 to this script, `-M protocol` is needed for the --decoders option:
#
#     rtl_433 -M protocol -F json | rtl_433_sensors.py sensors.json
#
# Prints a JSON line for each change:
#
# - new: first message of an unknown sensor
# - regular: the sensor has sent enough messages, it is most likely not a decoding error
# - missing: no message from a regular sensor for a longer time
# - back: a missing sensor sends again
#
# The list is kept in the given file. Show it, or the options to only run the decoders for the regular sensors, with:
#
#     rtl_433_sensors.py --list sensors.json
#     rtl_433 $(rtl_433_sensors.py --decoders sensors.json)
#
# Some sensors change the id with new batteries, they are then reported as missing and as new.

import argparse
import json
import os
import queue
import sys
import threading
import time

SENSOR_KEYS = ("model", "type", "subtype", "id", "channel")
MAX_SENSORS = 2000


def load(path):
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def save(path, sensors):
    # replace the file in one step, it is always complete
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(sensors, f, indent=1)
    os.replace(path + ".tmp", path)


def report(event, name, sensor):
    print(json.dumps({"event": event, "sensor": name, "count": sensor["count"],
                      "last": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(sensor["last"]))}), flush=True)


def update(sensors, data, now, args):
    """Add a message to the list."""
    name = "/".join(str(data[k]) for k in SENSOR_KEYS if k in data)
    sensor = sensors.get(name)
    if sensor is None:
        if len(sensors) >= MAX_SENSORS:
            # drop the oldest that is not regular, there are always some decoding errors
            others = [n for n, s in sensors.items() if s["state"] == "new"]
            if not others:
                return
            del sensors[min(others, key=lambda n: sensors[n]["last"])]
        sensor = sensors[name] = {"state": "new", "count": 1, "first": now, "last": now, "counted": now, "protocol": data.get("protocol")}
        report("new", name, sensor)
        return
    if now - sensor["counted"] < args.repeat:
        sensor["last"] = now  # a repeat of the same transmission
        return
    sensor["count"] += 1
    sensor["last"] = sensor["counted"] = now
    if data.get("protocol") is not None:
        sensor["protocol"] = data["protocol"]
    if sensor["state"] == "new" and sensor["count"] >= args.count:
        sensor["state"] = "regular"
        report("regular", name, sensor)
    elif sensor["state"] == "missing":
        sensor["state"] = "regular"
        report("back", name, sensor)


def check(sensors, now, started, args):
    """Look for sensors that stopped sending, the time before the start does not count."""
    for name, sensor in list(sensors.items()):
        if now - max(sensor["last"], started) < args.missing:
            continue
        if sensor["state"] == "regular":
            sensor["state"] = "missing"
            report("missing", name, sensor)
        elif sensor["state"] == "new":
            del sensors[name]


def read_lines(lines):
    for line in sys.stdin:
        lines.put(line)
    lines.put(None)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", help="file with the list of sensors")
    parser.add_argument("--count", type=int, default=5, help="messages until a sensor is regular (default: %(default)s)")
    parser.add_argument("--missing", type=float, default=3600, help="seconds until a sensor is missing (default: %(default)s)")
    parser.add_argument("--repeat", type=float, default=5, help="seconds to ignore repeats (default: %(default)s)")
    parser.add_argument("--list", action="store_true", help="show the list")
    parser.add_argument("--decoders", action="store_true", help="show the -R options for the regular sensors")
    args = parser.parse_args()

    sensors = load(args.file)
    if args.list:
        for name, sensor in sorted(sensors.items()):
            report(sensor["state"], name, sensor)
        return
    if args.decoders:
        protocols = {s["protocol"] for s in sensors.values() if s["state"] != "new" and s["protocol"]}
        if not protocols:
            sys.exit("No regular sensors with a protocol number, use rtl_433 -M protocol")
        print(" ".join(f"-R {p}" for p in sorted(protocols)))
        return

    lines = queue.Queue()
    threading.Thread(target=read_lines, args=(lines,), daemon=True).start()
    started = saved = time.time()
    try:
        while True:
            try:
                line = lines.get(timeout=1)
                if line is None:
                    break
                data = json.loads(line)
                if isinstance(data, dict) and "model" in data:
                    update(sensors, data, time.time(), args)
            except queue.Empty:
                pass
            except ValueError:
                pass  # not a JSON line
            check(sensors, time.time(), started, args)
            if time.time() - saved > 60:
                save(args.file, sensors)
                saved = time.time()
    finally:
        save(args.file, sensors)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
