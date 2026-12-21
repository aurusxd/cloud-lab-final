import math
import os

from flask import Flask, jsonify, redirect, render_template, request, url_for

app = Flask(__name__)

APP_ENV = os.getenv("APP_ENV", "local")
SERVICE_NAME = os.getenv("SERVICE_NAME", "smart-home-telemetry")
APP_PORT = int(os.getenv("APP_PORT", "8000"))
DAILY_LIMIT_KWH = float(os.getenv("DAILY_LIMIT_KWH", "3"))

SENSORS = [
    {"room": "living-room", "temp_c": 22.4, "humidity_pct": 45},
    {"room": "server-closet", "temp_c": 19.1, "humidity_pct": 38},
]
ROOM_NAMES = {"living-room": "Гостиная", "server-closet": "Серверная"}


def wants_html():
    return request.accept_mimetypes.best_match(["application/json", "text/html"]) == "text/html"


@app.after_request
def vary_by_accept(response):
    if request.endpoint in {"health", "sensors", "energy"}:
        response.vary.add("Accept")
    return response


@app.get("/")
def home():
    return redirect(url_for("sensors"))


@app.get("/health")
def health():
    if wants_html():
        return render_template("health.html", service=SERVICE_NAME, environment=APP_ENV)
    return jsonify(status="ok", service=SERVICE_NAME, env=APP_ENV)


@app.get("/sensors")
def sensors():
    if wants_html():
        return render_template("sensors.html", sensors=SENSORS, room_names=ROOM_NAMES)
    return jsonify(service=SERVICE_NAME, env=APP_ENV, sensors=SENSORS)


@app.get("/energy")
def energy():
    browser = wants_html()
    form = {key: request.args.get(key, "") for key in ("power_w", "hours")}
    if browser and not request.args:
        return render_template("energy.html", form=form, limit=DAILY_LIMIT_KWH)

    power_w = request.args.get("power_w", type=float)
    hours = request.args.get("hours", type=float)
    error = None
    if power_w is None or not math.isfinite(power_w) or power_w < 0:
        error = "power_w должно быть конечным неотрицательным числом"
        message = "Укажите неотрицательную мощность в ваттах."
    elif hours is None or not 0 <= hours <= 24:
        error = "hours должно быть числом от 0 до 24"
        message = "Укажите время работы от 0 до 24 часов."
    if error:
        if browser:
            return render_template("energy.html", form=form, limit=DAILY_LIMIT_KWH, error=message), 400
        return jsonify(error=error), 400

    consumption = (power_w / 1000) * hours
    result = round(consumption, 6)
    if browser:
        return render_template("energy.html", form=form, limit=DAILY_LIMIT_KWH,
                               result=result, over_limit=consumption > DAILY_LIMIT_KWH)
    return jsonify(
        service=SERVICE_NAME,
        energy_kwh=result,
        daily_limit_kwh=DAILY_LIMIT_KWH,
        over_limit=consumption > DAILY_LIMIT_KWH,
    )


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=APP_PORT)
