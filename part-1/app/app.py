import math
import os

from flask import Flask, jsonify, request

app = Flask(__name__)

APP_ENV = os.getenv("APP_ENV", "local")
SERVICE_NAME = os.getenv("SERVICE_NAME", "smart-home-telemetry")
APP_PORT = int(os.getenv("APP_PORT", "8000"))
DAILY_LIMIT_KWH = float(os.getenv("DAILY_LIMIT_KWH", "3"))

SENSORS = [
    {"room": "living-room", "temp_c": 22.4, "humidity_pct": 45},
    {"room": "server-closet", "temp_c": 19.1, "humidity_pct": 38},
]


@app.get("/health")
def health():
    return jsonify(status="ok", service=SERVICE_NAME, env=APP_ENV)


@app.get("/sensors")
def sensors():
    return jsonify(service=SERVICE_NAME, env=APP_ENV, sensors=SENSORS)


@app.get("/energy")
def energy():
    power_w = request.args.get("power_w", type=float)
    hours = request.args.get("hours", type=float)
    if power_w is None or not math.isfinite(power_w) or power_w < 0:
        return jsonify(error="power_w должно быть конечным неотрицательным числом"), 400
    if hours is None or not 0 <= hours <= 24:
        return jsonify(error="hours должно быть числом от 0 до 24"), 400

    consumption = (power_w / 1000) * hours
    return jsonify(
        service=SERVICE_NAME,
        energy_kwh=round(consumption, 6),
        daily_limit_kwh=DAILY_LIMIT_KWH,
        over_limit=consumption > DAILY_LIMIT_KWH,
    )


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=APP_PORT)
