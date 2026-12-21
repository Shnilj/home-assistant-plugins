"""Promotions: reading the sources, matching, notifying, and what must not happen."""

from datetime import date, datetime

import pytest

from app.ah import AHClient, AHError
from app.claude import Claude, ClaudeError
from app.controller import Controller
from app.lidl import LidlClient, LidlError
from app.promos import LidlFolder, PromoError, ah_offers, current, lidl_coupon_offers, make_offer, recent_products
from app.store import Store
from app.web.server import create_app

from test_boodschappen import FakeClaude, FakeHA, FakeLidl, FakeResponse, ticket

TODAY = date(2026, 12, 22)
SECTION = {"bonusGroupOrProducts": [
    {"bonusGroup": {"segmentDescription": "Alle Danone skyr", "discountDescription": "2e halve prijs",
                    "bonusStartDate": "2026-12-21", "bonusEndDate": "2026-12-27",
                    "products": [{"title": "Danone Skyr naturel"}]}},
    {"product": {"title": "AH Kipfilet", "bonusMechanism": "25% korting", "currentPrice": 5.99,
                 "priceBeforeBonus": 7.99, "salesUnitSize": "600 g", "bonusEndDate": "2026-12-27"}},
    {},
]}


class Clock:
    def __init__(self, *args):
        self.at = datetime(*args)

    def __call__(self):
        return self.at


class PromoLidl(FakeLidl):
    def __init__(self, tickets, raw=None):
        super().__init__(tickets)
        self.raw = raw or {"sections": []}

    def coupons(self):
        if isinstance(self.raw, Exception):
            raise self.raw
        return self.raw


class PromoClaude(FakeClaude):
    """Matches when the product name is in the title. Remembers what it was asked."""

    def __init__(self, answers):
        super().__init__(answers)
        self.asked = []
        self.fail = False
        self.pages = []

    def match_promos(self, offers, products):
        if self.fail:
            raise ClaudeError("nope")
        self.asked.append(([o["title"] for o in offers], [p["name"] for p in products]))
        return [(o["id"], p["id"]) for o in offers for p in products if p["name"].lower() in o["title"].lower()]

    def read_folder_pages(self, images):
        self.pages.append(len(images))
        return [{"title": "Skyr aardbei", "size": "450 g", "deal": "-20%", "price": 1.19, "note": ""}]


def mine(view):
    return [o for o in view["offers"] if o["products"]]


def coupon(title, end="2026-12-31T23:59:00Z", **extra):
    return dict({"title": title, "offerTitle": "-25%", "startValidityDate": "2026-12-20T00:00:00Z",
                 "endValidityDate": end, "isActivated": False}, **extra)


def setup(tmp_path, coupons, notify="notify.mobile_app_pocof7", **kw):
    names = {"SKYR NAT": ("Skyr", None, 0.9), "PROTEINREEP": ("Proteïnereep", None, 0.9),
             "EENMALIG": ("Truffel", None, 0.9)}
    claude = PromoClaude(names)
    lidl = PromoLidl([ticket("T3", "2026-12-19T10:00:00", ["SKYR NAT", "PROTEINREEP"]),
                      ticket("T2", "2026-12-10T10:00:00", ["SKYR NAT", "PROTEINREEP", "EENMALIG"])],
                     {"sections": [{"name": "x", "coupons": coupons}]})
    ha, clock = FakeHA(["melk"]), Clock(2026, 12, 22, 9, 30)
    ctl = Controller(Store(str(tmp_path / "config")), lidl=lidl, ha=ha, claude=claude, clock=clock,
                     notify_service=notify, panel_path="/hassio/ingress/x", **kw)
    ctl.sync()
    ha.notes.clear()
    ha.events.clear()
    return ctl, lidl, ha, claude, clock


# -- reading the sources ---------------------------------------------------

def test_ah_section_groups_and_products():
    group, product = ah_offers(SECTION, start="2026-12-21", end="2026-12-27")
    assert (group["title"], group["deal"], group["end"]) == ("Alle Danone skyr", "2e halve prijs", "2026-12-27")
    assert (product["price"], product["start"], product["detail"]) == (5.99, "2026-12-21", "600 g")
    assert not group["activate"]


def test_coupons_in_both_known_shapes():
    old = lidl_coupon_offers({"sections": [{"coupons": [coupon("Skyr")]}]})[0]
    new = lidl_coupon_offers({"sections": [{"promotions": [
        {"title": "Skyr", "discount": {"title": "-25%", "description": "per stuk"}, "isActivated": True,
         "validity": {"start": "2026-12-20T00:00:00Z", "end": "2026-12-31T00:00:00Z"}}]}]})[0]
    assert (old["deal"], old["activate"]) == ("-25%", True)
    assert (new["deal"], new["activate"], new["start"]) == ("-25% per stuk", False, "2026-12-20")


def test_expired_and_double_offers_go():
    a = make_offer("Lidl", "coupon", "Skyr", end="2026-12-21")
    b = make_offer("Lidl", "coupon", "Skyr", end="2026-12-22")
    assert current([a, b, dict(b)], TODAY) == [b]


def test_recent_products_needs_two_days():
    rows = [{"product_id": p, "product": p, "raw": p, "date": d} for p, d in [
        ("a", "2026-12-01"), ("a", "2026-12-08"), ("b", "2026-12-08"), ("b", "2026-12-08"),
        ("c", "2026-09-01"), ("c", "2026-12-08"), (None, "2026-12-08")]]
    assert [p["id"] for p in recent_products(rows, TODAY)] == ["a"]


class AHBonusSession:
    def __init__(self, broken=()):
        self.urls, self.broken = [], broken

    def post(self, url, headers=None, json=None, timeout=None):
        return FakeResponse(200, {"access_token": "a", "refresh_token": "r", "expires_in": 7199})

    def get(self, url, headers=None, params=None, timeout=None):
        self.urls.append(url)
        if any(b in url for b in self.broken):
            return FakeResponse(500, {})
        if url.endswith("/metadata"):
            return FakeResponse(200, {"periods": [{"bonusStartDate": "2026-12-21", "bonusEndDate": "2026-12-27", "tabs": [
                {"urlMetadataList": [{"url": "bonuspage/v2/section?category=Kaas", "bonusType": "NATIONAL"},
                                     {"url": "bonuspage/v2/section?category=Vlees", "bonusType": "NATIONAL"},
                                     {"url": "bonuspage/v2/section?x=gall", "bonusType": "GALL"}]}]}]})
        return FakeResponse(200, SECTION)


def test_ah_bonus_survives_a_broken_category_but_not_all():
    session = AHBonusSession(broken=("Kaas", "personal"))
    got = AHClient("seed", session=session).bonus()
    assert [s[1:] for s in got] == [(False, "2026-12-21", "2026-12-27")]
    assert not any("gall" in u for u in session.urls)
    assert all("//mobile-services" not in u.split("://")[1] for u in session.urls)
    with pytest.raises(AHError):
        AHClient("seed", session=AHBonusSession(broken=("section",))).bonus()


def test_lidl_coupons_uses_one_endpoint_only():
    class Session:
        def __init__(self, first):
            self.first, self.urls = first, []

        def post(self, url, **kw):
            return FakeResponse(200, {"access_token": "a", "expires_in": 600, "refresh_token": "r"})

        def get(self, url, **kw):
            self.urls.append(url)
            assert kw["headers"]["Country"] == "BE"
            if "promotionslist" in url:
                return self.first
            return FakeResponse(200, {"sections": [{"coupons": [coupon("B")]}]})

    good = Session(FakeResponse(200, {"sections": [{"promotions": [{"title": "A"}]}]}))
    assert LidlClient("s", session=good).coupons()["sections"][0]["promotions"]
    assert len(good.urls) == 1
    gone = Session(FakeResponse(404, {}))
    assert LidlClient("s", session=gone).coupons()["sections"][0]["coupons"][0]["title"] == "B"


# -- the folder ------------------------------------------------------------

class Page:
    def __init__(self, status=200, text="", body=None, content=b""):
        self.status_code, self.text, self._body, self.content = status, text, body, content

    def json(self):
        return self._body


class FolderSession:
    def __init__(self):
        self.images = 0

    def get(self, url, headers=None, timeout=None, params=None):
        if url == "https://www.lidl.be/":
            return Page(text='<a href="/c/nl-BE/folders/s1000">Folders</a><a href="https://evil.example/c/folder">x</a>')
        if url == "https://www.lidl.be/c/nl-BE/folders/s1000":
            return Page(text='<a href="https://www.lidl.be/l/nl/folder/week-52/ar/0">x</a>'
                             '<a href="https://www.lidl.be/l/nl/folder/wijnboek/ar/0">y</a>')
        if "leaflets.schwarz" in url:
            long = params["flyer_identifier"] == "wijnboek"
            return Page(body={"flyer": {"name": "Folder", "offerStartDate": "2026-12-21",
                                        "offerEndDate": "2027-03-01" if long else "2026-12-26",
                                        "pages": [{"image": "https://img.example/%d.jpg" % n} for n in range(6)]}})
        if url.startswith("https://img.example/"):
            self.images += 1
            return Page(content=b"<html>" if url.endswith("/5.jpg") else b"\xff\xd8\xff123")
        raise AssertionError(url)


def test_folder_is_found_and_brochures_are_skipped():
    folder = LidlFolder("BE", session=FolderSession())
    flyers = folder.current_flyers(TODAY)
    assert [(f["slug"], f["end"], len(f["pages"])) for f in flyers] == [("week-52", "2026-12-26", 6)]


def test_folder_address_must_be_https():
    with pytest.raises(PromoError):
        LidlFolder("BE", start_url="http://192.168.1.1/x", session=FolderSession()).slugs()


def test_folder_is_read_once_and_a_bad_page_is_skipped(tmp_path):
    session = FolderSession()
    ctl, _, ha, claude, clock = setup(tmp_path, [], folder=LidlFolder("BE", session=session))
    ctl.find_promos()
    assert claude.pages == [4, 1] and session.images == 6
    view = ctl.promos_view()
    assert view["sources"]["folder"]["ok"] and mine(view)[0]["price"] == 1.19
    clock.at = datetime(2026, 12, 23, 9, 30)
    ctl.find_promos()
    assert claude.pages == [4, 1]


# -- matching and telling --------------------------------------------------

def test_one_bundled_notification_and_only_once(tmp_path):
    ctl, _, ha, claude, clock = setup(tmp_path, [coupon("Skyr Milbona"), coupon("Proteïnereep, alle soorten"),
                                                 coupon("Truffel"), coupon("Tandpasta")])
    assert ctl.find_promos() == {"offers": 4, "matches": 2, "new": 2}
    assert claude.asked[0][1] == ["Proteïnereep", "Skyr"]  # the truffle was bought only once
    (service, title, message, extra), = ha.notes
    assert title == "2 promo's voor jou"
    assert message == "Lidl: Skyr (-25%), Proteïnereep (-25%)"
    assert extra["clickAction"] == "/hassio/ingress/x"
    assert [e[0] for e in ha.events] == ["boodschappen_promos"]
    for day in range(23, 32):
        clock.at = datetime(2026, 12, day, 9, 30)
        ctl.find_promos()
    assert len(ha.notes) == 1 and len(claude.asked) == 1


def test_offers_never_mention_what_was_paid(tmp_path):
    ctl, *_ = setup(tmp_path, [coupon("Skyr")])
    ctl.find_promos()
    offer = mine(ctl.promos_view())[0]
    assert set(offer["products"][0]) == {"id", "name", "on_list"}


def test_new_product_is_held_against_known_offers(tmp_path):
    ctl, lidl, ha, claude, clock = setup(tmp_path, [coupon("Truffel"), coupon("Skyr")])
    ctl.find_promos()
    lidl.tickets.insert(0, ticket("T4", "2026-12-22T10:00:00", ["EENMALIG"]))
    ctl.sync()
    clock.at = datetime(2026, 12, 23, 9, 30)
    ctl.find_promos()
    assert claude.asked[1] == (["Truffel", "Skyr"], ["Truffel"])
    assert [n[1] for n in ha.notes if "promo" in n[1]] == ["1 promo voor jou"] * 2


def test_a_failing_source_keeps_yesterdays_offers(tmp_path):
    ctl, lidl, ha, claude, clock = setup(tmp_path, [coupon("Skyr")])
    ctl.find_promos()
    lidl.raw = LidlError("stuk")
    clock.at = datetime(2026, 12, 23, 9, 30)
    ctl.find_promos()
    view = ctl.promos_view()
    assert len(mine(view)) == 1
    assert view["sources"]["coupons"] == {"ok": False, "count": 1, "error": "stuk"}
    assert ctl.promos_due()  # nothing worked: try again next round


def test_claude_failing_is_retried(tmp_path):
    ctl, _, ha, claude, clock = setup(tmp_path, [coupon("Skyr")])
    claude.fail = True
    assert ctl.find_promos()["matches"] == 0
    claude.fail = False
    assert ctl.find_promos()["matches"] == 1


def test_wrong_match_and_mute_stick(tmp_path):
    ctl, lidl, ha, claude, clock = setup(tmp_path, [coupon("Skyr"), coupon("Proteïnereep")])
    ctl.find_promos()
    client = create_app(ctl).test_client()
    offers = {o["title"]: o for o in mine(client.get("/api/promos").get_json())}
    skyr, bar = offers["Skyr"], offers["Proteïnereep"]
    assert client.post("/api/promos/unmatch", json={"offer_id": skyr["id"], "product_id": skyr["products"][0]["id"]}).status_code == 200
    body = client.post("/api/promos/mute", json={"product_id": bar["products"][0]["id"]}).get_json()
    assert mine(body) == [] and [m["name"] for m in body["muted"]] == ["Proteïnereep"]
    # The same coupon in another week: still not for this product.
    lidl.raw = {"sections": [{"coupons": [coupon("Skyr", end="2027-01-10T00:00:00Z")]}]}
    clock.at = datetime(2027, 1, 2, 9, 30)
    assert ctl.find_promos()["matches"] == 0
    assert client.post("/api/promos/mute", json={"product_id": "weg"}).status_code == 404


def test_merging_products_takes_the_promos_along(tmp_path):
    ctl, *_ = setup(tmp_path, [coupon("Skyr"), coupon("Proteïnereep")])
    ctl.find_promos()
    ids = {p["name"]: p["id"] for o in mine(ctl.promos_view()) for p in o["products"]}
    ctl.merge_products(list(ids.values()), "Skyr")
    assert {p["name"] for o in mine(ctl.promos_view()) for p in o["products"]} == {"Skyr"}


def test_due_once_a_day_by_day(tmp_path):
    ctl, _, _, _, clock = setup(tmp_path, [coupon("Skyr")])
    assert ctl.promos_due()
    ctl.find_promos()
    assert not ctl.promos_due()
    clock.at = datetime(2026, 12, 23, 3, 0)
    assert not ctl.promos_due()
    clock.at = datetime(2026, 12, 23, 9, 0)
    assert ctl.promos_due()
    ctl.promos_on = False
    assert not ctl.promos_due()
    assert create_app(ctl).test_client().post("/api/promos/search").status_code == 400


def test_on_list_is_seen_and_survives_a_restart(tmp_path):
    ctl, _, ha, _, clock = setup(tmp_path, [coupon("Skyr")])
    ctl.find_promos()
    ha.add("Skyr")
    again = Controller(Store(str(tmp_path / "config")), ha=ha, clock=clock)
    assert mine(again.promos_view())[0]["products"][0]["on_list"]
    assert again.view()["summary"]["promos"] == 1


def test_claude_pairs_are_checked(monkeypatch):
    claude = Claude("key")
    claude.last_stop = "end_turn"
    monkeypatch.setattr(claude, "_ask", lambda *a, **k: '[{"offer":1,"product":1},{"offer":9,"product":1},'
                                                        '{"offer":1,"product":0},{"offer":"x"},{"offer":1,"product":1}]')
    offers = [make_offer("Lidl", "coupon", "Skyr {x}", "-25%")]
    assert claude.match_promos(offers, [{"id": "p", "name": "Skyr", "texts": ["SKYR"]}]) == [(offers[0]["id"], "p")]
    assert claude.match_promos([], []) == []


def test_everything_is_listed_also_what_matches_nothing(tmp_path):
    ctl, _, ha, _, _ = setup(tmp_path, [coupon("Skyr"), coupon("Tandpasta")])
    ctl.find_promos()
    ha.add("tandpasta")
    offers = {o["title"]: o for o in ctl.promos_view()["offers"]}
    assert offers["Tandpasta"]["products"] == [] and offers["Tandpasta"]["on_list"]
    assert [p["name"] for p in offers["Skyr"]["products"]] == ["Skyr"]
    ctl.mute_promos(offers["Skyr"]["products"][0]["id"], True)  # muted: still in the full list
    assert len(ctl.promos_view()["offers"]) == 2 and mine(ctl.promos_view()) == []
    assert ctl.view()["summary"]["promos"] == 0
