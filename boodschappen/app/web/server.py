"""HTTP layer. Flask for routing, waitress for serving, no templating.

Every URL the page asks for is relative, because Home Assistant serves this
behind /api/hassio_ingress/<token>/ and absolute paths would escape it.
"""

from __future__ import annotations

import logging
import os
import threading

from flask import Flask, jsonify, request, send_from_directory

from ..controller import NotFound
from ..homeassistant import HomeAssistantError

LOG = logging.getLogger("boodschappen.web")
STATIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")


def create_app(controller):
    app = Flask(__name__, static_folder=None)

    @app.get("/")
    def index():
        return send_from_directory(STATIC, "index.html")

    @app.get("/static/<path:filename>")
    def static_files(filename):
        return send_from_directory(STATIC, filename)

    @app.get("/health")
    def health():
        return jsonify({"ok": True})

    @app.get("/api/state")
    def api_state():
        return jsonify(controller.view())

    @app.get("/api/receipts/<receipt_id>")
    def api_receipt(receipt_id):
        return jsonify(controller.receipt_detail(receipt_id))

    @app.post("/api/sync")
    def api_sync():
        return jsonify(controller.sync())

    @app.post("/api/items")
    def api_add():
        body = request.get_json(silent=True) or {}
        if body.get("product_id"):
            controller.add_product(body["product_id"])
        else:
            controller.add(body.get("summary"))
        return jsonify(controller.view())

    @app.post("/api/items/<path:uid>/done")
    def api_done(uid):
        body = request.get_json(silent=True) or {}
        controller.set_done(uid, bool(body.get("done", True)))
        return jsonify(controller.view())

    @app.post("/api/questions/<path:qid>")
    def api_answer(qid):
        body = request.get_json(silent=True) or {}
        controller.answer(qid, bool(body.get("yes")))
        return jsonify(controller.view())

    @app.errorhandler(NotFound)
    def not_found(err):
        return jsonify({"error": "Niet gevonden: %s" % (err.args[0] if err.args else "?")}), 404

    @app.errorhandler(ValueError)
    def bad_request(err):
        return jsonify({"error": str(err)}), 400

    @app.errorhandler(HomeAssistantError)
    def ha_error(err):
        return jsonify({"error": str(err)}), 502

    return app


def start_poller(controller, minutes):
    """Sync once at start, then every ``minutes``. Daemon thread."""
    stop = threading.Event()

    def loop():
        while not stop.is_set():
            try:
                controller.sync()
            except Exception:  # noqa: BLE001 — one bad sync must not end the loop
                LOG.exception("Synchroniseren mislukt")
            stop.wait(max(5, minutes) * 60)

    thread = threading.Thread(target=loop, name="sync", daemon=True)
    thread.start()
    return stop


def serve(controller, port=8095, poll_minutes=60):
    from waitress import serve as waitress_serve

    start_poller(controller, poll_minutes)
    app = create_app(controller)
    LOG.info("Boodschappen luistert op poort %d", port)
    waitress_serve(app, host="0.0.0.0", port=port, threads=4)
