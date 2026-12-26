#!/usr/bin/env python3

"""Find the best frequency and gain for your sensors with rtl_433's HTTP API."""

# Start rtl_433 with `rtl_433 -F http`, then this script, e.g.
#
#     rtl_433_scan.py -f 433.5M:434.5M:100k -t 5m
#     rtl_433_scan.py -f 433.92M -g 0,10,20,30,40 -t 2m -r 5
#
# Sensors often send only once in a minute, use a time of at least some minutes for each setting.
# All settings are tried in several rounds, that way a change over the day affects all settings the same.

import argparse
import json
import statistics
import threading
import time
import urllib.parse
import urllib.request

# These identify a sensor, other values change with each message
SENSOR_KEYS = ("model", "type", "subtype", "id", "channel")


def number(text):
    """Convert e.g. 433.92M or 250k."""
    factor = {"k": 1e3, "M": 1e6, "G": 1e9}.get(text[-1:], 1)
    return round(float(text.rstrip("kMG")) * factor)


def frequencies(text):
    """Convert a list of frequencies or start:stop:step ranges."""
    result = []
    for part in text.split(","):
        values = [number(v) for v in part.split(":")]
        if len(values) == 3 and values[2] > 0:
            result += range(values[0], values[1] + 1, values[2])
        elif len(values) == 1:
            result += values
        else:
            raise argparse.ArgumentTypeError("use a frequency or start:stop:step")
    return result


def seconds(text):
    """Convert e.g. 90, 90s, 5m, or 1h."""
    factor = {"s": 1, "m": 60, "h": 3600}.get(text[-1:], 1)
    return float(text.rstrip("smh")) * factor


class Receiver:
    """Control rtl_433 and collect the events."""

    def __init__(self, url):
        self.url = url
        self.events = []
        self.error = None
        self.send("report_meta", arg="level", val=1)
        self.stream = urllib.request.urlopen(url + "/stream", timeout=70)
        threading.Thread(target=self.listen, daemon=True).start()

    def send(self, cmd, **params):
        query = urllib.parse.urlencode(dict(params, cmd=cmd))
        with urllib.request.urlopen(f"{self.url}/cmd?{query}", timeout=10) as response:
            return response.read()

    def listen(self):
        try:
            for line in self.stream:
                if line.strip():  # there are empty lines to keep the connection open
                    event = json.loads(line)
                    if "model" in event:
                        self.events.append(event)
            self.error = "rtl_433 closed the connection"
        except (OSError, ValueError) as e:
            self.error = str(e)

    def collect(self, freq, gain, settle, duration):
        self.send("center_frequency", val=freq)
        if gain is not None:
            self.send("gain", arg=gain)
        time.sleep(settle)
        start = len(self.events)
        time.sleep(duration)
        if self.error:
            raise SystemExit(f"Connection lost: {self.error}")
        return self.events[start:]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("-u", "--url", default="http://127.0.0.1:8433", help="address of rtl_433 (default: %(default)s)")
    parser.add_argument("-f", "--freq", type=frequencies, default="433.52M:434.32M:100k",
                        help="frequencies or start:stop:step (default: %(default)s)")
    parser.add_argument("-g", "--gain", default="", help="gains to try, e.g. 0,10,20 (default: no change)")
    parser.add_argument("-t", "--time", type=seconds, default="2m", help="time for each setting and round (default: %(default)s)")
    parser.add_argument("-r", "--rounds", type=int, default=3, help="number of rounds (default: %(default)s)")
    parser.add_argument("-w", "--warmup", type=seconds, default="0", help="time to wait before the first round")
    parser.add_argument("--settle", type=seconds, default="1", help="time to ignore after a change (default: %(default)s)")
    parser.add_argument("--model", action="append", help="only count this model (can be used multiple times)")
    parser.add_argument("--apply", action="store_true", help="keep the best setting at the end")
    args = parser.parse_args()

    settings = [(f, g) for f in args.freq for g in (args.gain.split(",") if args.gain else [None])]
    total = args.warmup + len(settings) * args.rounds * (args.time + args.settle)
    print(f"{len(settings)} settings, {args.rounds} rounds, this takes {total / 60:.0f} minutes")

    receiver = Receiver(args.url.rstrip("/"))
    time.sleep(args.warmup)
    results = {setting: [] for setting in settings}
    for _ in range(args.rounds):
        for setting in settings:
            events = receiver.collect(*setting, args.settle, args.time)
            results[setting] += [e for e in events if not args.model or e["model"] in args.model]

    def name(setting):
        return f"-f {setting[0] / 1e6:g}M" + (f" -g {setting[1]}" if setting[1] is not None else "")

    def sensors(events):
        return len({tuple(str(e.get(k)) for k in SENSOR_KEYS) for e in events})

    def snr(events):
        values = [e["snr"] for e in events if "snr" in e]
        return statistics.median(values) if values else 0.0

    print(f"{'Setting':24} {'Messages':>8} {'Sensors':>8} {'SNR (dB)':>9}")
    for setting, events in results.items():
        print(f"{name(setting):24} {len(events):8} {sensors(events):8} {snr(events):9.1f}")

    best = max(settings, key=lambda s: (len(results[s]), snr(results[s])))
    if not results[best]:
        print("No messages received.")
        return
    print(f"Most messages with: rtl_433 {name(best)}")
    if args.apply:
        receiver.collect(*best, 0, 0)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nExiting.")
