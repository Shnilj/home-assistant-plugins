"""HTTP layer. Flask for routing, waitress for serving, no templating.

Every URL the page asks for is relative, because Home Assistant serves this
behind /api/hassio_ingress/<token>/ and absolute paths would escape it.
"""

from __future__ import annotations

import hmac
import logging
import os
import threading

from flask import Flask, jsonify, request, send_from_directory

from .. import VERSION
from ..claude import ClaudeError
from ..controller import NotFound
from ..homeassistant import HomeAssistantError
from ..ah import AHError
from ..lidl import LidlError

LOG = logging.getLogger("boodschappen.web")
STATIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")


MAX_UPLOAD = 12 * 1024 * 1024


def sniff(data, declared=""):
    """The media type of an upload, from its first bytes when the sender is vague."""
    declared = (declared or "").split(";")[0].strip().lower()
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:4] == b"%PDF":
        return "application/pdf"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    return declared


def read_upload(req):
    """(bytes, media type) from a multipart form (any field) or a raw body."""
    for storage in req.files.values():
        data = storage.read()
        if data:
            return data, sniff(data, storage.mimetype)
    data = req.get_data(cache=False)
    return data, sniff(data, req.content_type)


def upload_reply(result):
    receipt = result["receipt"]
    where = receipt.get("store_name") or receipt.get("store") or "ticket"
    if result["duplicate"]:
        return "Dit ticket had ik al (%s)." % where
    ticked = result["ticked"]
    return "%s gelezen: %d artikels, %s afgevinkt." % (
        where, receipt["count"], "niets" if not ticked else "%d item%s" % (ticked, "" if ticked == 1 else "s"))


def create_app(controller, upload=None):
    upload = upload or {}
    app = Flask(__name__, static_folder=None)
    app.config["MAX_CONTENT_LENGTH"] = MAX_UPLOAD

    def view():
        return dict(controller.view(), upload={"port": upload.get("port"), "token": upload.get("token")})

    @app.get("/")
    def index():
        # Version the asset URLs so a rebuilt add-on is never shown with a
        # cached app.js or style.css from the previous one.
        with open(os.path.join(STATIC, "index.html"), "r", encoding="utf-8") as handle:
            html = handle.read()
        for name in ("app.js", "style.css", "hs.css"):
            html = html.replace('static/%s"' % name, 'static/%s?v=%s"' % (name, VERSION))
        return html, 200, {"Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-cache"}

    @app.get("/static/<path:filename>")
    def static_files(filename):
        return send_from_directory(STATIC, filename)

    @app.get("/health")
    def health():
        return jsonify({"ok": True})

    @app.get("/api/state")
    def api_state():
        return jsonify(view())

    @app.post("/api/upload")
    def api_upload():
        data, media_type = read_upload(request)
        result = controller.ingest(data, media_type, keep_image=upload.get("keep_images", False))
        return jsonify(dict(result, message=upload_reply(result)))

    @app.get("/api/receipts/<receipt_id>")
    def api_receipt(receipt_id):
        return jsonify(controller.receipt_detail(receipt_id))

    @app.post("/api/rename-unnamed")
    def api_rename_unnamed():
        if not controller.claude or not controller.claude.configured:
            raise ValueError("Zonder Claude API-key kan ik de regels niet benoemen.")
        threading.Thread(target=controller.rename_unnamed, name="rename", daemon=True).start()
        return jsonify({"started": True, "lines": controller.unnamed_count()})

    @app.post("/api/lidl/login")
    def api_lidl_login():
        return jsonify(controller.lidl_login_start())

    @app.post("/api/lidl/code")
    def api_lidl_code():
        body = request.get_json(silent=True) or {}
        return jsonify(dict(controller.lidl_login_finish(body.get("pasted"), body.get("state")), **view()))

    @app.post("/api/ah/login")
    def api_ah_login():
        return jsonify(controller.ah_login_start())

    @app.post("/api/ah/code")
    def api_ah_code():
        body = request.get_json(silent=True) or {}
        return jsonify(dict(controller.ah_login_finish(body.get("pasted")), **view()))

    @app.get("/api/promos")
    def api_promos():
        return jsonify(controller.promos_view())

    @app.post("/api/promos/search")
    def api_promos_search():
        if not controller.promos_on:
            raise ValueError("Promo's zoeken staat uit in de opties.")
        if controller.status.get("syncing"):
            raise ValueError("De add-on is nog bezig. Probeer het zo meteen opnieuw.")
        threading.Thread(target=_quiet, args=(controller.find_promos,), name="promos", daemon=True).start()
        return jsonify({"started": True})

    @app.post("/api/promos/mute")
    def api_promos_mute():
        body = request.get_json(silent=True) or {}
        controller.mute_promos(body.get("product_id"), bool(body.get("muted", True)))
        return jsonify(controller.promos_view())

    @app.post("/api/promos/unmatch")
    def api_promos_unmatch():
        body = request.get_json(silent=True) or {}
        controller.unmatch_promo(body.get("offer_id"), body.get("product_id"))
        return jsonify(controller.promos_view())

    @app.get("/api/insights")
    def api_insights():
        return jsonify(controller.insights())

    @app.get("/api/search")
    def api_search():
        return jsonify({"query": request.args.get("q", ""), "results": controller.search(request.args.get("q"))})

    @app.get("/api/products/overview")
    def api_products_overview():
        return jsonify({"products": controller.products_overview()})

    @app.post("/api/products/merge")
    def api_products_merge():
        body = request.get_json(silent=True) or {}
        return jsonify(dict(view(), changed=controller.merge_products(body.get("ids"), body.get("name"))))

    @app.post("/api/products/<pid>/confirm")
    def api_product_confirm(pid):
        return jsonify(dict(view(), changed=controller.confirm_product(pid)))

    @app.post("/api/products/<pid>/not-grocery")
    def api_product_not_grocery(pid):
        return jsonify(dict(view(), changed=controller.product_not_grocery(pid)))

    @app.get("/api/products")
    def api_products():
        return jsonify({"products": controller.products()})

    @app.post("/api/lines")
    def api_relabel():
        body = request.get_json(silent=True) or {}
        result = controller.relabel(body.get("raw"), body.get("product"))
        return jsonify(dict(view(), changed=result))

    @app.post("/api/products/<pid>")
    def api_rename(pid):
        body = request.get_json(silent=True) or {}
        result = controller.rename_product(pid, body.get("name"))
        return jsonify(dict(view(), changed=result))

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
        return jsonify(view())

    @app.post("/api/items/<path:uid>/rename")
    def api_rename_item(uid):
        body = request.get_json(silent=True) or {}
        controller.rename_item(uid, body.get("summary"))
        return jsonify(view())

    @app.post("/api/items/<path:uid>/remove")
    def api_remove_item(uid):
        controller.remove_item(uid)
        return jsonify(view())

    @app.post("/api/items/<path:uid>/cart")
    def api_cart(uid):
        body = request.get_json(silent=True) or {}
        controller.set_cart(uid, bool(body.get("in_cart", True)))
        return jsonify(view())

    @app.post("/api/cart/checkout")
    def api_checkout():
        result = controller.checkout_cart()
        return jsonify(dict(view(), checkout=result))

    @app.post("/api/items/<path:uid>/done")
    def api_done(uid):
        body = request.get_json(silent=True) or {}
        controller.set_done(uid, bool(body.get("done", True)))
        return jsonify(view())

    @app.post("/api/questions/<path:qid>")
    def api_answer(qid):
        body = request.get_json(silent=True) or {}
        controller.answer(qid, bool(body.get("yes")))
        return jsonify(view())

    @app.errorhandler(NotFound)
    def not_found(err):
        return jsonify({"error": "Niet gevonden: %s" % (err.args[0] if err.args else "?")}), 404

    @app.errorhandler(ValueError)
    def bad_request(err):
        return jsonify({"error": str(err)}), 400

    @app.errorhandler(HomeAssistantError)
    def ha_error(err):
        return jsonify({"error": str(err)}), 502

    @app.errorhandler(AHError)
    def ah_error(err):
        return jsonify({"error": str(err)}), 502

    @app.errorhandler(LidlError)
    def lidl_error(err):
        return jsonify({"error": str(err)}), 502

    @app.errorhandler(ClaudeError)
    def claude_error(err):
        return jsonify({"error": str(err)}), 502

    @app.errorhandler(413)
    def too_big(err):
        return jsonify({"error": "Het bestand is te groot (max. 12 MB)."}), 413

    return app


def create_share_app(controller, token, keep_images=False):
    """The one URL a phone posts a shared receipt to, outside ingress.

    Lives on its own port, answers only POST /upload, and only with the right
    key (``Authorization: Bearer <key>``, or ``?key=``). Replies in plain text,
    because HTTP Shortcuts shows the reply as a toast.
    """
    app = Flask(__name__ + ".share", static_folder=None)
    app.config["MAX_CONTENT_LENGTH"] = MAX_UPLOAD

    def text(message, status=200):
        return message, status, {"Content-Type": "text/plain; charset=utf-8"}

    @app.get("/")
    def hello():
        return text("Boodschappen: stuur een ticket met POST /upload.")

    @app.post("/upload")
    def share_upload():
        given = (request.headers.get("Authorization") or "").replace("Bearer", "", 1).strip() \
            or request.args.get("key", "")
        if not token or not hmac.compare_digest(given, token):
            return text("Verkeerde of ontbrekende sleutel.", 401)
        data, media_type = read_upload(request)
        try:
            result = controller.ingest(data, media_type, keep_image=keep_images)
        except (ValueError, ClaudeError) as err:
            return text(str(err), 400)
        return text(upload_reply(result))

    @app.errorhandler(413)
    def too_big(err):
        return text("Het bestand is te groot (max. 12 MB).", 413)

    return app


def _quiet(job):
    try:
        job()
    except Exception:  # noqa: BLE001 — a background job reports in the log
        LOG.exception("Achtergrondtaak mislukt")


def start_poller(controller, minutes):
    """Sync once at start, then every ``minutes``. Daemon thread."""
    stop = threading.Event()

    def loop():
        while not stop.is_set():
            try:
                controller.sync()
                # Lines that only got their receipt text as a name (Claude was off
                # or failed) are retried on every round until Claude names them.
                if controller.claude and controller.claude.configured and controller.unnamed_count():
                    controller.rename_unnamed()
                if controller.promos_due():
                    controller.find_promos()
            except Exception:  # noqa: BLE001 — one bad sync must not end the loop
                LOG.exception("Synchroniseren mislukt")
            stop.wait(max(5, minutes) * 60)

    thread = threading.Thread(target=loop, name="sync", daemon=True)
    thread.start()
    return stop


def serve(controller, port=8095, poll_minutes=60, upload=None):
    from waitress import serve as waitress_serve

    upload = upload or {}
    start_poller(controller, poll_minutes)
    if upload.get("port") and upload.get("token"):
        share = create_share_app(controller, upload["token"], upload.get("keep_images", False))
        threading.Thread(
            target=waitress_serve, args=(share,),
            kwargs={"host": "0.0.0.0", "port": upload["port"], "threads": 2},
            name="share", daemon=True,
        ).start()
        LOG.info("Tickets delen kan op poort %d (POST /upload)", upload["port"])
    app = create_app(controller, upload)
    LOG.info("Boodschappen luistert op poort %d", port)
    waitress_serve(app, host="0.0.0.0", port=port, threads=4)
