"""Tests for Boodschappen — temp folders and fakes, no Supervisor, no network."""

import io
import json
import os
import sys
from datetime import date, datetime, timedelta

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import frequency, matching  # noqa: E402
from app.claude import Claude, ClaudeError  # noqa: E402
from app.controller import Controller, NotFound  # noqa: E402
from app.lidl import LidlAuthError, LidlClient  # noqa: E402
from app.receipts import amount, normalize_lidl  # noqa: E402
from app.store import Store  # noqa: E402
from app.web.server import create_app  # noqa: E402

NOW = datetime(2026, 12, 20, 18, 0, 0)


# -- fakes -----------------------------------------------------------------

def ticket(tid, when, names):
    return {
        "id": tid,
        "date": when,
        "totalAmount": "%.2f" % (len(names) * 1.5),
        "store": {"name": "Lidl", "locality": "Brugge"},
        "itemsLine": [
            {"name": n, "currentUnitPrice": "1,50", "quantity": "1", "isWeight": False,
             "originalAmount": "1,50", "discounts": []}
            for n in names
        ],
    }


class FakeLidl:
    configured = True

    def __init__(self, tickets):
        self.tickets = tickets  # newest first, like Lidl
        self.fetched = []

    def tickets_page(self, page):
        size = 2
        chunk = self.tickets[(page - 1) * size: page * size]
        return [{"id": t["id"], "date": t["date"]} for t in chunk], len(self.tickets), size

    def ticket(self, tid):
        self.fetched.append(tid)
        return next(t for t in self.tickets if t["id"] == tid)


class FakeHA:
    entity_id = "todo.shopping_list"

    def __init__(self, summaries):
        self.list = [{"uid": "u%d" % i, "summary": s, "status": "needs_action"} for i, s in enumerate(summaries)]
        self.events = []
        self.notes = []

    def fire_event(self, event_type, data):
        self.events.append((event_type, data))

    def notify(self, service, title, message, data=None):
        self.notes.append((service, title, message, data))

    def items(self):
        return [dict(i) for i in self.list]

    def add(self, summary):
        self.list.append({"uid": "u%d" % len(self.list), "summary": summary, "status": "needs_action"})

    def set_status(self, uid, completed):
        for item in self.list:
            if item["uid"] == uid:
                item["status"] = "completed" if completed else "needs_action"

    def rename(self, uid, summary):
        for item in self.list:
            if item["uid"] == uid:
                item["summary"] = summary

    def remove(self, uid):
        self.list = [i for i in self.list if i["uid"] != uid]

    def status_of(self, summary):
        return next(i["status"] for i in self.list if i["summary"] == summary)


class FakeClaude:
    configured = True

    def __init__(self, answers, receipt=None):
        self.answers = answers
        self.calls = []
        self.receipt = receipt
        self.reads = 0

    def read_receipt(self, data, media_type):
        self.reads += 1
        return json.loads(json.dumps(self.receipt))

    def map_lines(self, lines, products, open_items, store="Lidl"):
        self.calls.append(list(lines))
        out = []
        for line in lines:
            if line in self.answers:
                product, entry, conf = self.answers[line]
                out.append({"line": line, "product": product,
                            "list_entry": entry if entry in open_items else None, "confidence": conf})
        return out


def make(tmp_path, tickets, summaries, claude=None):
    store = Store(str(tmp_path / "config"))
    lidl, ha = FakeLidl(tickets), FakeHA(summaries)
    ctl = Controller(store, lidl=lidl, ha=ha, claude=claude, clock=lambda: NOW)
    return ctl, lidl, ha


# -- receipts --------------------------------------------------------------

def test_amount_reads_commas_points_and_thousands():
    assert amount("2,19") == 2.19
    assert amount("1.234,50") == 1234.5
    assert amount(" -0,40 ") == -0.4
    assert amount(None) == 0.0
    assert amount("nope") == 0.0


def test_normalize_items_line():
    raw = {"ticket": ticket("T1", "2026-12-19T10:12:00+01:00", ["HALFV. MELK 1L"])}
    raw["ticket"]["itemsLine"].append({"name": "BANANEN", "currentUnitPrice": "1,79",
                                       "quantity": "0,812", "isWeight": True, "originalAmount": "1,45",
                                       "discounts": [{"description": "Lidl Plus", "amount": "-0,20"}]})
    r = normalize_lidl(raw)
    assert r["id"] == "T1"
    assert r["date"] == "2026-12-19T10:12:00"
    assert r["store_name"] == "Lidl Brugge"
    assert r["lines"][1] == {"raw": "BANANEN", "quantity": 0.812, "unit": "kg", "unit_price": 1.79,
                             "amount": 1.45, "discount": 0.2, "article_id": ""}


def test_normalize_printed_receipt_skips_weight_lines():
    html = (
        '<span class="article" data-art-id="1" data-art-description="KIPFILET" data-unit-price="5.49">KIPFILET 5,49</span>'
        '<span class="article" data-art-id="2" data-art-description="TOMATEN" data-unit-price="2.99" data-art-quantity="0.5">TOMATEN</span>'
        '<span class="article" data-art-id="2" data-art-description="TOMATEN" data-unit-price="2.99">0,500 kg x 2,99</span>'
    )
    r = normalize_lidl({"id": "T9", "date": "2026-12-01T09:00:00", "htmlPrintedReceipt": html, "totalAmount": 0})
    assert [l["raw"] for l in r["lines"]] == ["KIPFILET", "TOMATEN"]
    assert r["lines"][1]["unit"] == "kg"
    assert r["total"] == 6.99


# -- matching --------------------------------------------------------------

def test_words_drop_sizes_and_punctuation():
    assert matching.words("HALFV. MELK 1L") == ["halfv", "melk"]
    assert matching.words("Proteïne Repen 4x60g") == ["proteine", "repen"]


def test_score_and_list_cover():
    assert matching.score("HALFV. MELK 1L", "Halfvolle melk") == 1.0
    assert matching.score("BIO HAVERDR.", "Halfvolle melk") == 0.0
    assert matching.list_entry_covers("melk", "Halfvolle melk")
    assert matching.list_entry_covers("platte kaas", "Magere platte kaas")
    assert not matching.list_entry_covers("havermelk", "Halfvolle melk")
    assert not matching.list_entry_covers("", "Melk")


def test_tidy_name():
    assert matching.tidy_name("HALFV. MELK 1L") == "Halfv. melk"


# -- frequency -------------------------------------------------------------

def test_regulars_need_three_days_and_sort_by_ratio():
    rows = []
    for d in ("2026-12-01", "2026-12-07", "2026-12-13"):
        rows.append({"product_id": "kwark", "product": "Kwark", "date": d + "T10:00:00"})
    for d in ("2026-12-01", "2026-12-11", "2026-12-18"):
        rows.append({"product_id": "repen", "product": "Repen", "date": d + "T10:00:00"})
    rows.append({"product_id": "once", "product": "Once", "date": "2026-12-01T10:00:00"})
    out = frequency.regulars(rows, today=date(2026, 12, 20))
    assert [r["product_id"] for r in out] == ["kwark", "repen"]
    assert out[0]["interval"] == 6 and out[0]["since"] == 7 and out[0]["ratio"] == 1.17


# -- controller ------------------------------------------------------------

def test_sync_with_claude_ticks_off_and_asks(tmp_path):
    tickets = [ticket("T2", "2026-12-19T10:00:00", ["HALFV. MELK 1L", "BIO HAVERDR.", "STATIEGELD"]),
               ticket("T1", "2026-11-01T10:00:00", ["BANANEN"])]
    claude = FakeClaude({
        "HALFV. MELK 1L": ("Halfvolle melk", "melk", 0.95),
        "BIO HAVERDR.": ("Havermelk", "havermelk", 0.6),
        "STATIEGELD": (None, None, 0.9),
        "BANANEN": ("Bananen", None, 0.99),
    })
    ctl, lidl, ha = make(tmp_path, tickets, ["melk", "havermelk", "brood"], claude)
    assert ctl.sync() == {"new": 2}
    assert len(claude.calls) == 1  # one batch for all new lines
    assert ha.status_of("melk") == "completed"
    assert ha.status_of("havermelk") == "completed"
    assert ha.status_of("brood") == "needs_action"
    # unconfirmed AI guesses that ticked something off become questions
    assert {q["raw"] for q in ctl.state["questions"]} == {"HALFV. MELK 1L", "BIO HAVERDR."}
    assert ctl.state["aliases"]["STATIEGELD"]["product"] is None
    # purchases.jsonl has one line per article, named
    with open(ctl.store.purchases_path, encoding="utf-8") as handle:
        rows = [json.loads(l) for l in handle]
    assert {r["product"] for r in rows} == {"Halfvolle melk", "Havermelk", None, "Bananen"}
    # a second sync fetches nothing new
    assert ctl.sync() == {"new": 0}
    assert lidl.fetched == ["T2", "T1"]


def test_old_tickets_never_tick_off(tmp_path):
    tickets = [ticket("T1", "2026-11-01T10:00:00", ["HALFV. MELK 1L"])]
    claude = FakeClaude({"HALFV. MELK 1L": ("Halfvolle melk", "melk", 0.95)})
    ctl, _, ha = make(tmp_path, tickets, ["melk"], claude)
    ctl.sync()
    assert ha.status_of("melk") == "needs_action"
    assert ctl.state["questions"] == []


def test_answer_no_puts_item_back_and_remembers(tmp_path):
    tickets = [ticket("T2", "2026-12-19T10:00:00", ["BIO HAVERDR."])]
    claude = FakeClaude({"BIO HAVERDR.": ("Havermelk", "havermelk", 0.6)})
    ctl, _, ha = make(tmp_path, tickets, ["havermelk"], claude)
    ctl.sync()
    qid = ctl.state["questions"][0]["id"]
    ctl.answer(qid, False)
    assert ha.status_of("havermelk") == "needs_action"
    alias = ctl.state["aliases"]["BIO HAVERDR."]
    assert alias["confirmed"] and ctl.store.product_name(alias["product"]) != "Havermelk"
    assert ctl.state["rejected"]["BIO HAVERDR."]
    with pytest.raises(NotFound):
        ctl.answer(qid, True)


def test_answer_yes_confirms(tmp_path):
    tickets = [ticket("T2", "2026-12-19T10:00:00", ["HALFV. MELK 1L"])]
    claude = FakeClaude({"HALFV. MELK 1L": ("Halfvolle melk", "melk", 0.95)})
    ctl, _, ha = make(tmp_path, tickets, ["melk"], claude)
    ctl.sync()
    ctl.answer(ctl.state["questions"][0]["id"], True)
    assert ctl.state["aliases"]["HALFV. MELK 1L"]["confirmed"] is True
    assert ha.status_of("melk") == "completed"
    assert ctl.state["questions"] == []


def test_confirmed_alias_ticks_off_without_asking(tmp_path):
    tickets = [ticket("T2", "2026-12-19T10:00:00", ["HALFV. MELK 1L"])]
    ctl, _, ha = make(tmp_path, tickets, ["melk"])
    pid = ctl.store.product("Halfvolle melk")
    ctl.state["aliases"]["HALFV. MELK 1L"] = {"product": pid, "source": "user", "confirmed": True}
    ctl.sync()
    assert ha.status_of("melk") == "completed"
    assert ctl.state["questions"] == []


def test_without_claude_words_or_raw_names(tmp_path):
    tickets = [ticket("T2", "2026-12-19T10:00:00", ["HALFV. MELK 1L", "WC PAPIER 8ROL"])]
    ctl, _, ha = make(tmp_path, tickets, ["Halfvolle melk", "brood"])
    ctl.store.product("Halfvolle melk")
    ctl.sync()
    assert ha.status_of("Halfvolle melk") == "completed"
    names = {p["name"] for p in ctl.state["products"].values()}
    assert "Wc papier 8rol" in names or any(n.lower().startswith("wc papier") for n in names)


def test_claude_failure_falls_back(tmp_path):
    class Broken(FakeClaude):
        def map_lines(self, *a, **k):
            raise ClaudeError("kapot")
    tickets = [ticket("T2", "2026-12-19T10:00:00", ["BANANEN"])]
    ctl, _, _ = make(tmp_path, tickets, [], Broken({}))
    assert ctl.sync() == {"new": 1}
    assert ctl.state["aliases"]["BANANEN"]["source"] == "raw"
    assert "kapot" in ctl.state["log"][0]["text"]


def test_lidl_auth_error_is_reported(tmp_path):
    class Refusing(FakeLidl):
        def tickets_page(self, page):
            raise LidlAuthError("geweigerd")
    store = Store(str(tmp_path / "c"))
    ctl = Controller(store, lidl=Refusing([]), ha=FakeHA([]), clock=lambda: NOW)
    assert ctl.sync()["error"] == "geweigerd"
    assert ctl.status["lidl"] == "auth"


def test_suggestions_have_the_most_bought_first(tmp_path):
    claude = FakeClaude({"A": ("Appels", None, 0.9), "M": ("Melk", None, 0.9), "O": ("Oud", None, 0.9)})
    old = [ticket("O%d" % n, "2024-01-0%dT10:00:00" % n, ["O"]) for n in (3, 2, 1)]
    ctl, *_ = make(tmp_path, [ticket("T2", "2026-12-19T10:00:00", ["A", "M"]),
                              ticket("T1", "2026-12-12T10:00:00", ["M"])] + old, [], claude)
    ctl.sync()
    assert ctl.view()["product_names"] == ["Melk", "Appels", "Oud"]


def test_regulars_drop_what_is_no_longer_bought():
    today = date(2026, 12, 22)

    def bought(pid, *ago):
        return [{"product_id": pid, "product": pid, "date": (today - timedelta(days=n)).isoformat()} for n in ago]

    rows = (bought("sushi", 1596, 1604, 1612, 1620) + bought("gestopt", 100, 108, 116, 124)
            + bought("vakantie", 50, 58, 66) + bought("zelden", 200, 290, 360)
            + bought("vroeger wekelijks", 10, 40, 70, *range(700, 800, 7)))
    out = {r["product_id"]: r for r in frequency.regulars(rows, today=today)}
    assert set(out) == {"vakantie", "zelden", "vroeger wekelijks"}
    assert out["vroeger wekelijks"]["interval"] == 30  # the habit of now, not of two years ago
    assert out["vroeger wekelijks"]["times"] == 3


def test_view_and_regulars(tmp_path):
    days = ["2026-12-18", "2026-12-12", "2026-12-06", "2026-11-30"]
    tickets = [ticket("T%d" % i, d + "T10:00:00", ["KWARK MAGER"]) for i, d in enumerate(days)]
    claude = FakeClaude({"KWARK MAGER": ("Magere platte kaas", None, 0.9)})
    ctl, _, ha = make(tmp_path, tickets, ["brood"], claude)
    ctl.sync()
    v = ctl.view()
    assert v["summary"]["open"] == 1
    assert v["regulars"][0]["name"] == "Magere platte kaas"
    assert v["regulars"][0]["interval"] == 6
    assert v["regulars"][0]["on_list"] is False
    pid = v["regulars"][0]["product_id"]
    ctl.add_product(pid)
    assert ctl.view()["regulars"][0]["on_list"] is True
    detail = ctl.receipt_detail("T0")
    assert detail["lines"][0]["product"] == "Magere platte kaas"


# -- lidl client -----------------------------------------------------------

class FakeResponse:
    def __init__(self, status, body):
        self.status_code = status
        self._body = body

    def json(self):
        return self._body


class FakeSession:
    def __init__(self):
        self.posts = []
        self.gets = []

    def post(self, url, **kw):
        self.posts.append(kw["data"]["refresh_token"])
        n = len(self.posts)
        return FakeResponse(200, {"access_token": "a%d" % n, "expires_in": 600, "refresh_token": "r%d" % n})

    def get(self, url, **kw):
        self.gets.append((url, kw.get("params")))
        if url.endswith("/tickets"):
            return FakeResponse(200, {"tickets": [{"id": "X"}], "totalCount": 1, "size": 25})
        if "/v3/" in url:
            return FakeResponse(404, {})
        return FakeResponse(200, {"id": "X"})


def test_lidl_rotates_and_keeps_refresh_token(tmp_path):
    path = str(tmp_path / "token.json")
    session = FakeSession()
    client = LidlClient("seed", token_path=path, session=session)
    tickets, total, size = client.tickets_page()
    assert tickets == [{"id": "X"}] and total == 1
    assert client.ticket("X") == {"id": "X"}  # v3 404 -> v2
    assert session.posts == ["seed"]
    saved = json.load(open(path))
    assert saved == {"seed": "seed", "refresh_token": "r1", "saved": saved["saved"]}
    # restart with the same option: the rotated token wins
    again = LidlClient("seed", token_path=path, session=FakeSession())
    assert again._refresh == "r1"
    # a new option value wins over the saved one
    fresh = LidlClient("new-seed", token_path=path, session=FakeSession())
    assert fresh._refresh == "new-seed"


# -- claude client ---------------------------------------------------------

def test_claude_parses_json_and_filters():
    class S:
        def post(self, url, **kw):
            assert kw["headers"]["x-api-key"] == "k"
            assert kw["json"]["model"] == "m"
            text = 'Here:\n[{"line": "BANANEN", "product": "Bananen", "list_entry": "bananen", "confidence": 0.9},' \
                   '{"line": "NOT ASKED", "product": "X"},' \
                   '{"line": "STATIEGELD", "product": null, "list_entry": "fake", "confidence": "x"}]'
            return FakeResponse(200, {"content": [{"type": "text", "text": text}]})
    out = Claude("k", "m", session=S()).map_lines(["BANANEN", "STATIEGELD"], ["Bananen"], ["bananen"])
    assert out == [
        {"line": "BANANEN", "product": "Bananen", "list_entry": "bananen", "confidence": 0.9},
        {"line": "STATIEGELD", "product": None, "list_entry": None, "confidence": 0.0},
    ]


# -- http ------------------------------------------------------------------

def test_http_endpoints(tmp_path):
    tickets = [ticket("T2", "2026-12-19T10:00:00", ["HALFV. MELK 1L"])]
    claude = FakeClaude({"HALFV. MELK 1L": ("Halfvolle melk", "melk", 0.95)})
    ctl, _, ha = make(tmp_path, tickets, ["melk"], claude)
    client = create_app(ctl).test_client()
    assert client.get("/").status_code == 200
    assert client.get("/static/app.js").status_code == 200
    assert client.post("/api/sync").get_json() == {"new": 1}
    state = client.get("/api/state").get_json()
    assert state["question"]["raw"] == "HALFV. MELK 1L"
    assert state["summary"]["by_ticket"] == 1
    r = client.post("/api/questions/" + state["question"]["id"], json={"yes": True})
    assert r.status_code == 200 and r.get_json()["question"] is None
    assert client.post("/api/items", json={"summary": "  kaas "}).status_code == 200
    assert ha.list[-1]["summary"] == "kaas"
    assert client.post("/api/items", json={"summary": " "}).status_code == 400
    assert client.post("/api/items/u0/done", json={"done": False}).status_code == 200
    assert ha.status_of("melk") == "needs_action"
    # by hand, bought only once it is in the cart
    assert client.post("/api/items/u0/done", json={"done": True}).status_code == 400
    assert client.post("/api/items/u0/cart", json={"in_cart": True}).get_json()["summary"]["in_cart"] == 1
    assert client.post("/api/items/u0/done", json={"done": True}).status_code == 200
    assert ha.status_of("melk") == "completed"
    assert client.get("/api/receipts/nope").status_code == 404
    assert client.get("/api/receipts/T2").get_json()["lines"][0]["product"] == "Halfvolle melk"


def test_supervisor_token_falls_back_to_s6_file(tmp_path, monkeypatch):
    from app.homeassistant import supervisor_token
    saved = tmp_path / "SUPERVISOR_TOKEN"
    saved.write_text("from-s6\n")
    monkeypatch.delenv("SUPERVISOR_TOKEN", raising=False)
    assert supervisor_token(str(saved)) == "from-s6"
    monkeypatch.setenv("SUPERVISOR_TOKEN", "from-env")
    assert supervisor_token(str(saved)) == "from-env"
    monkeypatch.delenv("SUPERVISOR_TOKEN")
    assert supervisor_token(str(tmp_path / "missing")) == ""


# -- shared receipts -------------------------------------------------------

READ = {
    "store": "Lidl", "store_name": "Lidl Oostkamp", "date": "2026-12-20T17:55:00", "total": 6.86,
    "currency": "EUR",
    "lines": [
        {"raw": "SKYR YOGHURT", "quantity": 3, "unit": "st", "unit_price": 1.79, "amount": 5.37,
         "discount": 0.81, "article_id": ""},
        {"raw": "BANAAN RFA", "quantity": 0.78, "unit": "kg", "unit_price": 1.13, "amount": 0.88,
         "discount": 0, "article_id": ""},
    ],
}
JPEG = b"\xff\xd8\xff\xe0fake-jpeg"


def shared(tmp_path, summaries=("skyr", "bananen")):
    claude = FakeClaude({"SKYR YOGHURT": ("Skyr", "skyr", 0.95), "BANAAN RFA": ("Bananen", "bananen", 0.95)}, READ)
    store = Store(str(tmp_path / "config"))
    ha = FakeHA(list(summaries))
    ctl = Controller(store, lidl=None, ha=ha, claude=claude, clock=lambda: NOW)
    return ctl, ha, claude


def test_ingest_reads_names_and_ticks_off(tmp_path):
    ctl, ha, claude = shared(tmp_path)
    result = ctl.ingest(JPEG, "image/jpeg")
    assert result["duplicate"] is False and result["ticked"] == 2
    assert ha.status_of("skyr") == "completed" and ha.status_of("bananen") == "completed"
    assert result["receipt"]["store_name"] == "Lidl Oostkamp"
    receipt = ctl.store.receipts()[0]
    assert receipt["id"].startswith("upload-") and receipt["source"] == "upload"
    assert not os.path.exists(os.path.join(ctl.store.receipts_dir, "images"))
    # the same file again is recognised without asking Claude
    assert ctl.ingest(JPEG, "image/jpeg")["duplicate"] is True
    assert claude.reads == 1


def test_ingest_spots_the_same_purchase_from_another_source(tmp_path):
    ctl, _, claude = shared(tmp_path)
    ctl.ingest(JPEG, "image/jpeg")
    assert ctl.ingest(JPEG + b"-screenshot-2", "image/jpeg")["duplicate"] is True
    assert claude.reads == 2 and len(ctl.store.receipts()) == 1


def test_ingest_keeps_image_when_asked(tmp_path):
    ctl, _, _ = shared(tmp_path)
    ctl.ingest(JPEG, "image/jpeg", keep_image=True)
    images = os.listdir(os.path.join(ctl.store.receipts_dir, "images"))
    assert len(images) == 1 and images[0].endswith(".jpg")


def test_ingest_needs_claude(tmp_path):
    store = Store(str(tmp_path / "c"))
    ctl = Controller(store, ha=FakeHA([]), claude=None, clock=lambda: NOW)
    with pytest.raises(ValueError):
        ctl.ingest(JPEG, "image/jpeg")


def test_sniff_and_share_app(tmp_path):
    from app.web.server import create_share_app, sniff
    assert sniff(JPEG, "application/octet-stream") == "image/jpeg"
    assert sniff(b"%PDF-1.7", "") == "application/pdf"
    assert sniff(b"????", "image/png") == "image/png"
    ctl, ha, _ = shared(tmp_path)
    client = create_share_app(ctl, "geheim").test_client()
    assert client.post("/upload", data=JPEG).status_code == 401
    assert client.post("/upload?key=fout", data=JPEG).status_code == 401
    r = client.post("/upload", data=JPEG, headers={"Authorization": "Bearer geheim",
                                                    "Content-Type": "application/octet-stream"})
    assert r.status_code == 200
    assert r.get_data(as_text=True) == "Lidl Oostkamp gelezen: 2 artikels, 2 items afgevinkt."
    r = client.post("/upload?key=geheim", data={"photo": (io.BytesIO(JPEG), "t.jpg")},
                    content_type="multipart/form-data")
    assert r.get_data(as_text=True) == "Dit ticket had ik al (Lidl Oostkamp)."


def test_panel_upload(tmp_path):
    ctl, ha, _ = shared(tmp_path)
    client = create_app(ctl, {"port": 8094, "token": "k"}).test_client()
    assert client.get("/api/state").get_json()["upload"] == {"port": 8094, "token": "k"}
    r = client.post("/api/upload", data={"file": (io.BytesIO(JPEG), "t.jpg")}, content_type="multipart/form-data")
    assert r.status_code == 200 and r.get_json()["ticked"] == 2
    # every state-returning action keeps the upload details
    r = client.post("/api/items", json={"summary": "kaas"})
    assert r.get_json()["upload"] == {"port": 8094, "token": "k"}
    html = client.get("/").get_data(as_text=True)
    assert 'static/app.js?v=' in html and 'static/hs.css?v=' in html


def test_read_receipt_parses_vision_answer():
    class S:
        def post(self, url, **kw):
            content = kw["json"]["messages"][0]["content"]
            assert content[0]["type"] == "image" and content[0]["source"]["media_type"] == "image/jpeg"
            text = json.dumps({"store": "Lidl", "store_name": "Lidl Oostkamp", "date": "2026-12-14T19:55:00",
                               "total": "46,96", "lines": [
                                   {"raw": " SKYR  YOGHURT ", "quantity": 3, "unit_price": 1.79, "amount": 5.37, "discount": -0.81},
                                   {"raw": "BANAAN RFA", "quantity": 0.78, "unit": "kg", "unit_price": 1.13, "amount": 0.88},
                                   {"raw": "", "amount": 1}]})
            return FakeResponse(200, {"content": [{"type": "text", "text": "```json\n" + text + "\n```"}]})
    r = Claude("k", session=S()).read_receipt(JPEG, "image/jpg")
    assert r["total"] == 46.96 and r["store_name"] == "Lidl Oostkamp"
    assert r["lines"][0] == {"raw": "SKYR YOGHURT", "quantity": 3, "unit": "st", "unit_price": 1.79,
                             "amount": 5.37, "discount": 0.81, "article_id": ""}
    assert r["lines"][1]["unit"] == "kg" and len(r["lines"]) == 2
    with pytest.raises(ClaudeError):
        Claude("k", session=S()).read_receipt(b"x", "text/plain")


def test_upload_key_is_made_once(tmp_path):
    from app.main import upload_key
    path = str(tmp_path / "key")
    first = upload_key("", path)
    assert first and upload_key("", path) == first
    assert upload_key("eigen", path) == "eigen"


# -- fixing guesses --------------------------------------------------------

def test_relabel_applies_to_history_and_clears_questions(tmp_path):
    tickets = [ticket("T2", "2026-12-19T10:00:00", ["BIO HAVERDR."]),
               ticket("T1", "2026-11-01T10:00:00", ["BIO HAVERDR."])]
    claude = FakeClaude({"BIO HAVERDR.": ("Havermelk", "havermelk", 0.6)})
    ctl, _, _ = make(tmp_path, tickets, ["havermelk"], claude)
    ctl.sync()
    assert ctl.state["questions"]
    ctl.relabel("BIO HAVERDR.", "Haverdrank")
    assert ctl.state["questions"] == []
    names = {p["name"] for p in ctl.products()}
    assert "Haverdrank" in names and "Havermelk" not in names  # unused product dropped
    with open(ctl.store.purchases_path, encoding="utf-8") as handle:
        rows = [json.loads(l) for l in handle]
    assert [r["product"] for r in rows] == ["Haverdrank", "Haverdrank"]
    ctl.relabel("BIO HAVERDR.", None)
    assert ctl.receipt_detail("T1")["lines"][0]["product"] is None
    with pytest.raises(ValueError):
        ctl.relabel(" ", "x")


def test_rename_and_merge_products(tmp_path):
    ctl, _, _ = make(tmp_path, [], [])
    a = ctl.store.product("Skyr")
    b = ctl.store.product("Skyr yoghurt")
    ctl.state["aliases"]["SKYR"] = {"product": a, "source": "ai", "confirmed": False}
    ctl.state["aliases"]["SKYR YOGHURT"] = {"product": b, "source": "ai", "confirmed": False}
    assert ctl.rename_product(a, "Skyr naturel")["name"] == "Skyr naturel"
    merged = ctl.rename_product(a, "skyr YOGHURT")
    assert merged["product_id"] == b
    assert a not in ctl.state["products"]
    assert ctl.state["aliases"]["SKYR"]["product"] == b
    with pytest.raises(NotFound):
        ctl.rename_product("nope", "x")
    with pytest.raises(ValueError):
        ctl.rename_product(b, "  ")


def test_fix_endpoints(tmp_path):
    ctl, _, _ = shared(tmp_path)
    ctl.ingest(JPEG, "image/jpeg")
    client = create_app(ctl, {"port": 8094, "token": "k"}).test_client()
    products = client.get("/api/products").get_json()["products"]
    assert [p["name"] for p in products] == ["Bananen", "Skyr"]
    r = client.post("/api/lines", json={"raw": "SKYR YOGHURT", "product": "Skyr yoghurt"})
    assert r.status_code == 200 and r.get_json()["changed"]["product"] == "Skyr yoghurt"
    assert r.get_json()["upload"]["token"] == "k"
    pid = r.get_json()["changed"]["product_id"]
    r = client.post("/api/products/" + pid, json={"name": "Skyr naturel"})
    assert r.get_json()["changed"]["name"] == "Skyr naturel"
    assert client.post("/api/products/nope", json={"name": "x"}).status_code == 404


# -- search ----------------------------------------------------------------

def test_search_finds_products_and_receipt_texts(tmp_path):
    tickets = [ticket("T2", "2026-12-19T10:00:00", ["PROTEINE PASTA 250G", "BANANEN"]),
               ticket("T1", "2026-12-01T10:00:00", ["PROTEINE PASTA 250G", "PROT.PASTA FUSILLI"])]
    claude = FakeClaude({"PROTEINE PASTA 250G": ("Proteïnepasta", None, 0.9),
                         "PROT.PASTA FUSILLI": ("Proteïnepasta", None, 0.9),
                         "BANANEN": ("Bananen", None, 0.9)})
    ctl, _, _ = make(tmp_path, tickets, [], claude)
    ctl.sync()
    found = ctl.search("proteinepasta")
    assert [(r["raw"], r["times"]) for r in found] == [("PROTEINE PASTA 250G", 2), ("PROT.PASTA FUSILLI", 1)]
    assert found[0]["last"].startswith("2026-12-19") and found[0]["unit_price"] == 1.5
    assert found[0]["stores"] == ["Lidl"]
    assert [r["raw"] for r in ctl.search("fusilli")] == ["PROT.PASTA FUSILLI"]
    assert [r["raw"] for r in ctl.search("Banaan")] == ["BANANEN"]
    assert ctl.search("  ") == []
    client = create_app(ctl).test_client()
    data = client.get("/api/search?q=pasta").get_json()
    assert data["query"] == "pasta" and len(data["results"]) == 2


# -- insights --------------------------------------------------------------

def test_insights(tmp_path):
    def t(tid, when, names, price):
        raw = ticket(tid, when, names)
        for line in raw["itemsLine"]:
            line["currentUnitPrice"] = price
            line["originalAmount"] = price
        raw["totalAmount"] = None
        return raw
    tickets = [t("T3", "2026-12-19T10:00:00", ["SKYR", "CHIPS"], "1,79"),
               t("T2", "2026-11-10T10:00:00", ["SKYR", "CHIPS"], "1,69"),
               t("T1", "2026-10-02T10:00:00", ["SKYR"], "1,69")]
    claude = FakeClaude({"SKYR": ("Skyr", "skyr", 0.95), "CHIPS": ("Chips", None, 0.9)})
    ctl, _, _ = make(tmp_path, tickets, ["skyr"], claude)
    ctl.sync()
    d = ctl.insights()
    assert d["receipts"] == 3
    assert d["month"]["label"] == "dec" and d["month"]["spent"] == 3.58 and d["month"]["previous"] == 3.38
    assert [m["label"] for m in d["months"]] == ["jul", "aug", "sep", "okt", "nov", "dec"]
    assert d["months"][-2]["spent"] == 3.38
    skyr = next(p for p in d["prices"] if p["name"] == "Skyr")
    assert skyr["first"] == 1.69 and skyr["last"] == 1.79 and skyr["change"] == 0.059
    assert d["top"][0]["name"] == "Skyr"
    # only the recent ticket was checked against the list: skyr on it, chips not
    assert d["list"] == {"receipts": 1, "on_list": 1, "off_list": 1, "share": 0.5, "impulse": []}
    assert create_app(ctl).test_client().get("/api/insights").status_code == 200


# -- signing in to Lidl Plus from the panel --------------------------------

class TokenSession(FakeSession):
    def __init__(self):
        super().__init__()
        self.exchanged = []

    def post(self, url, **kw):
        data = kw["data"]
        if data.get("grant_type") == "authorization_code":
            self.exchanged.append(data)
            if data["code"] == "BAD":
                return FakeResponse(400, {})
            return FakeResponse(200, {"access_token": "a", "expires_in": 600, "refresh_token": "fresh"})
        return super().post(url, **kw)


def test_login_url_and_exchange(tmp_path):
    import base64, hashlib
    from urllib.parse import parse_qs, urlparse
    session = TokenSession()
    client = LidlClient("", country="BE", language="nl", token_path=str(tmp_path / "t.json"), session=session)
    assert not client.configured
    url, state, verifier = client.login_url()
    q = {k: v[0] for k, v in parse_qs(urlparse(url).query).items()}
    assert url.startswith("https://accounts.lidl.com/connect/authorize?")
    assert q["client_id"] == "LidlPlusNativeClient" and q["redirect_uri"] == "com.lidlplus.app://callback"
    assert q["scope"] == "openid profile offline_access lpprofile lpapis"
    assert q["Country"] == "BE" and q["language"] == "nl-BE" and q["state"] == state
    expected = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    assert q["code_challenge"] == expected and q["code_challenge_method"] == "S256"
    assert client.exchange_code("ABC", verifier) == "fresh"
    assert session.exchanged[0]["code_verifier"] == verifier
    assert client.configured and json.load(open(tmp_path / "t.json"))["refresh_token"] == "fresh"
    # survives a restart with the option still empty
    assert LidlClient("", token_path=str(tmp_path / "t.json"), session=FakeSession())._refresh == "fresh"
    with pytest.raises(LidlAuthError):
        client.exchange_code("BAD", verifier)


def test_controller_login_flow(tmp_path):
    session = TokenSession()
    lidl = LidlClient("", token_path=str(tmp_path / "t.json"), session=session)
    store = Store(str(tmp_path / "c"))
    ctl = Controller(store, lidl=lidl, ha=FakeHA([]), clock=lambda: NOW)
    ctl._sync_quietly = lambda: None
    started = ctl.lidl_login_start()
    pasted = "Failed to launch 'com.lidlplus.app://callback?code=9F8E7D6C5B4A39281716&scope=openid&state=%s' because" % started["state"]
    assert ctl.lidl_login_finish(pasted) == {"ok": True}
    assert session.exchanged[-1]["code"] == "9F8E7D6C5B4A39281716"
    assert ctl.status["lidl"] == "ok"
    with pytest.raises(ValueError):  # that attempt is used up
        ctl.lidl_login_finish("com.lidlplus.app://callback?code=ABCDEF0123456789ABCD")
    ctl.lidl_login_start()
    assert ctl.lidl_login_finish("ABCDEF0123456789ABCDEF")["ok"]  # a bare code works too
    with pytest.raises(ValueError):
        ctl.lidl_login_finish("hallo")
    client = create_app(ctl).test_client()
    assert "url" in client.post("/api/lidl/login").get_json()
    r = client.post("/api/lidl/code", json={"pasted": "com.lidlplus.app://callback?code=BAD"})
    assert r.status_code == 502


def test_panel_stays_responsive_during_a_slow_sync(tmp_path):
    import threading, time as _t
    gate = threading.Event()

    class SlowLidl(FakeLidl):
        def ticket(self, tid):
            gate.wait(5)
            return super().ticket(tid)

    store = Store(str(tmp_path / "c"))
    ctl = Controller(store, lidl=SlowLidl([ticket("T1", "2026-12-19T10:00:00", ["BANANEN"])]),
                     ha=FakeHA(["bananen"]), clock=lambda: NOW)
    worker = threading.Thread(target=ctl.sync)
    worker.start()
    _t.sleep(0.1)
    started = _t.time()
    assert ctl.view()["summary"]["open"] == 1
    assert ctl.sync() == {"new": 0, "busy": True}
    assert _t.time() - started < 1
    gate.set()
    worker.join(5)
    assert ctl.store.receipts()


# -- robust naming ---------------------------------------------------------

def test_claude_salvages_a_cut_off_list_and_splits_on_max_tokens():
    calls = []

    class S:
        def post(self, url, **kw):
            prompt = kw["json"]["messages"][0]["content"]
            asked = [l[2:] for l in prompt.split("Receipt lines from Lidl:\n")[1].split("\n\nFor every")[0].split("\n")]
            calls.append(asked)
            if len(asked) > 2:
                return FakeResponse(200, {"stop_reason": "max_tokens", "content": [{"type": "text", "text": "[{\"line\": \"A\""}]})
            body = ",".join('{"line": "%s", "product": "P%s", "list_entry": null, "confidence": 0.9}' % (l, l) for l in asked)
            # the second half comes back cut off after its first object
            text = "[" + body + "]" if asked[0] == "A" else "[" + body.split("},")[0] + "}, {\"line\": \"D"
            return FakeResponse(200, {"stop_reason": "end_turn", "content": [{"type": "text", "text": text}]})

    out = Claude("k", session=S()).map_lines(["A", "B", "C", "D"], [], [])
    assert [o["line"] for o in out] == ["A", "B", "C"]
    assert calls[0] == ["A", "B", "C", "D"] and calls[1] == ["A", "B"]


def test_rename_unnamed_retries_raw_lines(tmp_path):
    class Flaky(FakeClaude):
        broken = True

        def map_lines(self, lines, products, open_items, store="Lidl"):
            if self.broken:
                raise ClaudeError("Claude gaf geen JSON-lijst terug.")
            return super().map_lines(lines, products, open_items, store)

    claude = Flaky({"HALFV. MELK 1L": ("Halfvolle melk", None, 0.9), "BANANEN": ("Bananen", None, 0.9)})
    tickets = [ticket("T1", "2026-11-01T10:00:00", ["HALFV. MELK 1L", "BANANEN"])]
    ctl, _, _ = make(tmp_path, tickets, [], claude)
    ctl.sync()
    assert ctl.unnamed_count() == 2
    assert "1 groepen" in ctl.state["log"][0]["text"] or "groepen" in ctl.state["log"][0]["text"]
    # a hand fix is never overwritten
    ctl.relabel("BANANEN", "Bananen (bio)")
    claude.broken = False
    assert ctl.rename_unnamed() == {"renamed": 1, "left": 0}
    assert ctl.unnamed_count() == 0
    names = {p["name"] for p in ctl.products()}
    assert names == {"Halfvolle melk", "Bananen (bio)"}
    assert create_app(ctl).test_client().get("/api/state").get_json()["status"]["unnamed"] == 0


# -- Albert Heijn ----------------------------------------------------------

from app.ah import AHAuthError, AHClient  # noqa: E402
from app.receipts import normalize_ah  # noqa: E402

AH_DETAIL = {
    "id": "R1",
    "products": [
        {"id": 767898, "quantity": 2, "name": "AH HALFVOLLE MELK", "price": {"amount": 1.19}, "amount": {"amount": 2.38}},
        {"id": 1, "quantity": 0.52, "name": "BANANEN", "price": None, "amount": {"amount": 1.04}},
    ],
    "discounts": [{"name": "BONUS AH MELK", "amount": {"amount": -0.60}}],
}


class AHSession:
    def __init__(self):
        self.posts = []

    def post(self, url, headers=None, json=None, timeout=None):
        self.posts.append((url, headers, json))
        if url.endswith("/auth/token"):
            if json["code"] == "BAD":
                return FakeResponse(400, {})
            return FakeResponse(200, {"access_token": "a1", "refresh_token": "r1", "expires_in": 7199})
        if url.endswith("/auth/token/refresh"):
            return FakeResponse(200, {"access_token": "a2", "refresh_token": "r2", "expires_in": 7199})
        if url.endswith("/graphql"):
            assert headers["Authorization"].startswith("Bearer ")
            if "posReceiptsPage" in json["query"]:
                return FakeResponse(200, {"data": {"posReceiptsPage": {"posReceipts": [
                    {"id": "R1", "dateTime": "2026-12-20T15:04:00Z", "totalAmount": {"amount": 2.82}}]}}})
            return FakeResponse(200, {"data": {"posReceiptDetails": AH_DETAIL}})
        raise AssertionError(url)


def test_normalize_ah():
    r = normalize_ah(AH_DETAIL, {"id": "R1", "dateTime": "2026-12-20T15:04:00Z", "totalAmount": {"amount": 2.82}})
    assert r["id"] == "ah-R1" and r["store"] == "Albert Heijn" and r["date"] == "2026-12-20T16:04:00"  # UTC -> Brussels
    assert r["total"] == 2.82
    assert r["lines"][0] == {"raw": "AH HALFVOLLE MELK", "quantity": 2, "unit": "st", "unit_price": 1.19,
                             "amount": 2.38, "discount": 0, "article_id": "767898"}
    assert r["lines"][1]["unit"] == "kg" and r["lines"][1]["unit_price"] == 2.0
    assert r["discounts"] == [{"name": "BONUS AH MELK", "amount": 0.6}]


def test_ah_client_sites_login_and_rotation(tmp_path):
    be = AHClient(site="be", session=AHSession())
    assert be.login_url() == "https://login.ah.be/login?client_id=appie-be-ios&response_type=code&redirect_uri=appie://login-exit"
    nl = AHClient(site="nl")
    assert nl.login_url().startswith("https://login.ah.nl/login?client_id=appie-ios&")
    assert AHClient.code_from("Failed to launch 'appie://login-exit?code=abc-123_XYZ' because") == "abc-123_XYZ"
    assert AHClient.code_from("abc123def456") == "abc123def456"
    assert AHClient.code_from("hoi") == ""
    session = AHSession()
    path = str(tmp_path / "ah.json")
    client = AHClient(site="be", token_path=path, session=session)
    assert not client.configured
    assert client.exchange_code("CODE") == "r1"
    url, headers, body = session.posts[0]
    assert url == "https://api.ah.be/mobile-auth/v1/auth/token" and body == {"clientId": "appie-be-ios", "code": "CODE"}
    assert headers["x-application"] == "AHBEWEBSHOP"
    assert client.receipts_page()[0]["id"] == "R1"
    client._expires = 0  # expired: the next call refreshes and the new refresh token is kept
    client.receipt("R1")
    assert json.load(open(path))["refresh_token"] == "r2"
    assert AHClient(site="be", token_path=path, session=AHSession())._refresh == "r2"
    assert AHClient(site="nl", token_path=path, session=AHSession())._refresh == ""  # other site, other account
    with pytest.raises(AHAuthError):
        client.exchange_code("BAD")


def test_sync_ah_receipts_and_login(tmp_path):
    session = AHSession()
    ah = AHClient(site="be", token_path=str(tmp_path / "ah.json"), session=session)
    claude = FakeClaude({"AH HALFVOLLE MELK": ("Halfvolle melk", "melk", 0.95), "BANANEN": ("Bananen", None, 0.9)})
    store = Store(str(tmp_path / "c"))
    ha = FakeHA(["melk"])
    ctl = Controller(store, lidl=None, ha=ha, claude=claude, ah=ah, clock=lambda: NOW)
    ctl._sync_quietly = lambda: None
    assert ctl.sync() == {"new": 0}
    assert ctl.status["ah"] == "missing"
    assert ctl.ah_login_start()["url"].startswith("https://login.ah.be/")
    assert ctl.ah_login_finish("appie://login-exit?code=CODE") == {"ok": True}
    assert ctl.sync() == {"new": 1}
    assert ctl.status["ah"] == "ok"
    assert ha.status_of("melk") == "completed"
    assert ctl.sync() == {"new": 0}
    d = ctl.insights()
    assert d["months"][-1]["saved"] == 0.6
    view = ctl.view()
    assert view["status"]["ah_configured"] and view["status"]["ah_site"] == "be"
    client = create_app(ctl).test_client()
    assert client.post("/api/ah/login").get_json()["site"] == "be"
    assert client.post("/api/ah/code", json={"pasted": "hoi"}).status_code == 400


# -- duplicates between shared and fetched receipts ------------------------

def test_same_purchase():
    from app.controller import same_purchase
    a = {"store": "Lidl", "date": "2026-12-19T10:00:00", "total": 12.40}
    assert same_purchase(a, {"store": "LIDL", "date": "2026-12-19T10:01:00", "total": 12.40})
    assert same_purchase(a, {"store": "Lidl Oostkamp", "date": "2026-12-19T11:00:00", "total": 12.44})
    assert not same_purchase(a, {"store": "Lidl", "date": "2026-12-19T10:00:00", "total": 12.60})
    assert not same_purchase(a, {"store": "Lidl", "date": "2026-12-20T10:00:00", "total": 12.40})
    assert not same_purchase(a, {"store": "Albert Heijn", "date": "2026-12-19T10:00:00", "total": 12.40})
    assert same_purchase({"store": "AH", "date": "2026-12-19T10:00:00", "total": 3},
                         {"store": "Albert Heijn", "date": "2026-12-19T10:30:00", "total": 3})


def test_fetch_after_share_keeps_the_fetched_receipt(tmp_path):
    shared_read = dict(READ, date="2026-12-19T10:01:00", total=3.0)
    claude = FakeClaude({"SKYR YOGHURT": ("Skyr", None, 0.9), "BANANEN": ("Bananen", None, 0.9),
                         "BANAAN RFA": ("Bananen", None, 0.9)}, shared_read)
    tickets = [ticket("T1", "2026-12-19T10:00:00+01:00", ["SKYR YOGHURT", "BANANEN"])]
    store = Store(str(tmp_path / "c"))
    lidl = FakeLidl([])
    ctl = Controller(store, lidl=lidl, ha=FakeHA([]), claude=claude, clock=lambda: NOW)
    ctl.ingest(JPEG, "image/jpeg")                      # shared first
    assert [r["id"][:7] for r in store.receipts()] == ["upload-"]
    lidl.tickets = tickets                               # then Lidl has it too
    ctl.sync()
    ids = [r["id"] for r in store.receipts()]
    assert ids == ["T1"]
    assert os.listdir(os.path.join(store.receipts_dir, "replaced"))[0].endswith(".json")
    assert "Dubbel ticket opgeruimd" in " ".join(e["text"] for e in ctl.state["log"])
    # and sharing it again now is recognised
    assert ctl.ingest(JPEG + b"x", "image/jpeg")["duplicate"] is True


# -- products page ---------------------------------------------------------

def test_products_overview_merge_and_not_grocery(tmp_path):
    tickets = [ticket("T2", "2026-12-19T10:00:00", ["SKYR", "SKYR NATUREL", "TASJE"]),
               ticket("T1", "2026-12-01T10:00:00", ["SKYR"])]
    claude = FakeClaude({"SKYR": ("Skyr", None, 0.9), "SKYR NATUREL": ("Skyr naturel", None, 0.9),
                         "TASJE": ("Tasje", None, 0.9)})
    ctl, _, _ = make(tmp_path, tickets, [], claude)
    ctl.sync()
    over = {p["name"]: p for p in ctl.products_overview()}
    assert over["Skyr"]["times"] == 2 and over["Skyr"]["texts"][0]["raw"] == "SKYR"
    assert over["Skyr"]["unsure"] is True and over["Skyr"]["last"].startswith("2026-12-19")
    ids = [over["Skyr"]["id"], over["Skyr naturel"]["id"]]
    merged = ctl.merge_products(ids, "Skyr naturel")
    assert merged["product_id"] == over["Skyr naturel"]["id"]
    over = {p["name"]: p for p in ctl.products_overview()}
    assert set(over) == {"Skyr naturel", "Tasje"}
    assert over["Skyr naturel"]["times"] == 3 and over["Skyr naturel"]["unsure"] is False
    assert ctl.merge_products(ids[1:] + [over["Tasje"]["id"]], "Iets nieuws")["name"] == "Iets nieuws"
    with pytest.raises(ValueError):
        ctl.merge_products(ids[:1], "x")
    with pytest.raises(NotFound):
        ctl.merge_products(["nope", "nada"], "x")
    pid = ctl.products_overview()[0]["id"]
    ctl.relabel("TASJE", "Tasje")
    tasje = next(p for p in ctl.products_overview() if p["name"] == "Tasje")
    ctl.state["aliases"]["TASJE"]["confirmed"] = False
    ctl.confirm_product(tasje["id"])
    assert next(p for p in ctl.products_overview() if p["name"] == "Tasje")["unsure"] is False
    ctl.product_not_grocery(tasje["id"])
    ctl.product_not_grocery(pid)
    assert ctl.products_overview() == []
    client = create_app(ctl).test_client()
    assert client.get("/api/products/overview").get_json() == {"products": []}
    assert client.post("/api/products/merge", json={"ids": ["a"], "name": "x"}).status_code == 400
    assert client.post("/api/products/nope/not-grocery").status_code == 404


# -- editing list items ----------------------------------------------------

def test_rename_and_remove_list_items(tmp_path):
    ctl, _, ha = make(tmp_path, [], ["melk", "brood"])
    ctl.store.product("Halfvolle melk")
    client = create_app(ctl).test_client()
    state = client.get("/api/state").get_json()
    assert state["product_names"] == ["Halfvolle melk"]
    r = client.post("/api/items/u0/rename", json={"summary": "Halfvolle melk"})
    assert r.status_code == 200 and ha.list[0]["summary"] == "Halfvolle melk"
    assert client.post("/api/items/u0/rename", json={"summary": " "}).status_code == 400
    r = client.post("/api/items/u1/remove")
    assert [i["summary"] for i in ha.list] == ["Halfvolle melk"]
    assert r.get_json()["summary"]["open"] == 1


def test_ha_rename_and_remove_calls():
    from app.homeassistant import HomeAssistant
    calls = []

    class S:
        def post(self, url, headers=None, json=None, timeout=None):
            calls.append((url.rsplit("/", 1)[1], json))
            return FakeResponse(200, {})
    FakeResponse.content = b""
    ha = HomeAssistant("todo.shopping_list", token="t", session=S())
    ha.rename("u1", "Melk")
    ha.remove("u1")
    assert calls == [("update_item", {"item": "u1", "rename": "Melk", "entity_id": "todo.shopping_list"}),
                     ("remove_item", {"item": ["u1"], "entity_id": "todo.shopping_list"})]


# -- notifications ---------------------------------------------------------

def test_fetched_tickets_fire_events_and_notify(tmp_path):
    tickets = [ticket("T2", "2026-12-19T10:00:00", ["HALFV. MELK 1L", "BANANEN"])]
    claude = FakeClaude({"HALFV. MELK 1L": ("Halfvolle melk", "melk", 0.95), "BANANEN": ("Bananen", None, 0.9)})
    store = Store(str(tmp_path / "c"))
    ha = FakeHA(["melk"])
    ctl = Controller(store, lidl=FakeLidl(tickets), ha=ha, claude=claude, clock=lambda: NOW,
                     notify_service="notify.mobile_app_pocof7", panel_path="/hassio/ingress/abc_boodschappen")
    ctl.sync()
    assert ha.events[0][0] == "boodschappen_receipt"
    assert ha.events[0][1]["ticked"] == 1 and ha.events[0][1]["articles"] == 2
    service, title, message, data = ha.notes[0]
    assert service == "notify.mobile_app_pocof7" and title == "Nieuw ticket: Lidl Brugge"
    assert message == "€ 3,00 · 2 artikels · 1 afgevinkt op je lijst"
    assert data["clickAction"] == "/hassio/ingress/abc_boodschappen"
    ctl.sync()
    assert len(ha.notes) == 1  # nothing new, nothing sent


def test_many_tickets_one_summary_and_no_service_no_notification(tmp_path):
    tickets = [ticket("T%d" % i, "2026-12-%02dT10:00:00" % (i + 1), ["BANANEN"]) for i in range(5)]
    store = Store(str(tmp_path / "c"))
    ha = FakeHA([])
    ctl = Controller(store, lidl=FakeLidl(tickets), ha=ha, clock=lambda: NOW, notify_service="notify.x")
    ctl.sync()
    assert [n[1] for n in ha.notes] == ["5 nieuwe tickets"]
    assert len(ha.events) == 5
    ha2 = FakeHA([])
    ctl2 = Controller(Store(str(tmp_path / "d")), lidl=FakeLidl(tickets[:1]), ha=ha2, clock=lambda: NOW)
    ctl2.sync()
    assert ha2.notes == [] and len(ha2.events) == 1


def test_panel_path(monkeypatch):
    from app.main import panel_path
    monkeypatch.setenv("HOSTNAME", "1a2b3c4d-boodschappen")
    assert panel_path() == "/hassio/ingress/1a2b3c4d_boodschappen"
    monkeypatch.setenv("HOSTNAME", "local")
    assert panel_path() == ""


# -- cart ------------------------------------------------------------------

def test_cart_flow(tmp_path):
    tickets = [ticket("T2", "2026-12-19T10:00:00", ["HALFV. MELK 1L"])]
    claude = FakeClaude({"HALFV. MELK 1L": ("Halfvolle melk", "melk", 0.95)})
    ctl, lidl, ha = make(tmp_path, [], ["melk", "brood", "kaas"], claude)
    ctl.set_cart("u0", True)
    ctl.set_cart("u1", True)
    v = ctl.view()
    assert [i["in_cart"] for i in v["open"]] == [True, True, False] and v["summary"]["in_cart"] == 2
    with pytest.raises(ValueError):
        ctl.set_done("u2", True)
    # a ticket ticks off without the cart and takes it out of the cart
    lidl.tickets = tickets
    ctl.sync()
    assert ha.status_of("melk") == "completed" and "u0" not in ctl.state["cart"]
    assert ctl.checkout_cart() == {"done": 1}
    assert ha.status_of("brood") == "completed" and ctl.state["cart"] == {}
    # an item removed elsewhere drops out of the cart
    ctl.set_cart("u2", True)
    ha.remove("u2")
    ctl.view()
    assert ctl.state["cart"] == {}


def test_saved_per_receipt(tmp_path):
    from app.controller import receipt_saved
    assert receipt_saved({"lines": [{"discount": 0.81}, {"discount": 0}], "discounts": [{"amount": 0.6}]}) == 1.41
    tickets = [ticket("T1", "2026-12-19T10:00:00", ["SKYR"])]
    tickets[0]["itemsLine"][0]["discounts"] = [{"amount": "-0,30"}]
    ctl, _, _ = make(tmp_path, tickets, [])
    ctl.sync()
    assert ctl.view()["receipts"][0]["saved"] == 0.3
    d = ctl.receipt_detail("T1")
    assert d["saved"] == 0.3 and d["discounts"] == [] and d["lines"][0]["discount"] == 0.3
