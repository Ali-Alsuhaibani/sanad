"""Pretend to be the sensors on three machines. Run it while the app is running.

Pump 7 slowly overheats, so the app should open a fault for it by itself.
Lathe 2 has one short jump in vibration, which the app should ignore.
A real device, such as an ESP32, would send the same request.
"""
import random
import time
from pathlib import Path

import httpx

URL = "http://127.0.0.1:8000/readings"
MACHINES = [("Compressor 1", "Hall A"), ("Lathe 2", "Hall B"), ("Pump 7", "Hall B")]


def reading(machine, step):
    temperature = 55 + random.uniform(-2, 2)
    vibration = 3 + random.uniform(-0.5, 0.5)
    if machine == "Pump 7":
        temperature += min(step * 1.5, 45)
    if machine == "Lathe 2" and step == 8:
        vibration = 9
    return round(temperature, 1), round(vibration, 1)


def main():
    key = (Path(__file__).parent / "sensor_key.txt").read_text().strip()
    print("Sending readings. Press Ctrl+C to stop.")
    step = 0
    while True:
        for machine, location in MACHINES:
            temperature, vibration = reading(machine, step)
            response = httpx.post(URL, headers={"X-Sensor-Key": key}, json={
                "machine": machine, "location": location,
                "temperature": temperature, "vibration": vibration,
            })
            response.raise_for_status()
            faults = response.json()["faults"]
            print(f"{machine:13} {temperature:5} °C {vibration:4} mm/s", f"-> order #{faults[0]}" if faults else "")
        step += 1
        time.sleep(1)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("Stopped.")
    except FileNotFoundError:
        print("Start the app first: uvicorn main:app")
    except httpx.TransportError:
        print("The app is not running. Start it with: uvicorn main:app")
