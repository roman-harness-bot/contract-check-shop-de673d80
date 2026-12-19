import asyncio

import pytest

import logic
from appkit import Context, Delivery, Policies, State
from appkit.world import WorldError


class World:
    def __init__(self, tickets=None, money=None):
        self.tickets = tickets or {}
        self.money = money or {}
        self.calls, self.seen, self.fail = [], {}, {}
        self.keys = []

    async def call(self, tool, args, idempotency_key=None):
        if idempotency_key:
            self.keys.append((tool, idempotency_key))
        if idempotency_key in self.seen:
            return self.seen[idempotency_key]
        if self.fail.get(tool):
            raise WorldError(self.fail[tool].pop(0), tool=tool)
        self.calls.append((tool, args))
        out = {}
        if tool == "helpdesk_get_ticket":
            out = self.tickets[args["ticket_id"]]
        elif tool == "helpdesk_search":
            out = [t for t, v in self.tickets.items() if v.get("order_id") == args["query"]]
        elif tool == "payments_get":
            if args["order_id"] not in self.money:
                raise WorldError("order not_found")
            out = {"remaining": self.money[args["order_id"]]}
        elif tool == "payments_refund":
            if args["amount"] > self.money[args["order_id"]]:
                raise WorldError("exceeds_remaining")
            self.money[args["order_id"]] -= args["amount"]
            out = {"refund_id": f"RF-{len(self.calls)}"}
        if idempotency_key:
            self.seen[idempotency_key] = out
        return out

    def of(self, tool):
        return [a for t, a in self.calls if t == tool]


def ticket(text, order="HO-1", customer="C1"):
    return {"customer": customer, "order_id": order, "text": text, "status": "open"}


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    async def sleep(_):
        pass
    monkeypatch.setattr(logic, "_sleep", sleep)


@pytest.fixture
def run(tmp_path):
    state = State(str(tmp_path / "s.db"))

    def go(world, kind="ticket.created", reader=None, **payload):
        ctx = Context(world, state, Policies([]), "p", "1", "2026-03-02T09:00:00Z", reader)
        return asyncio.run(logic.handle(Delivery("r", kind, ctx.virtual_now, payload), ctx))
    return go


def test_refund_is_capped_told_noticed_and_solved_once(run):
    w = World({"TK-1": ticket("Please refund €50.00")}, {"HO-1": 3000})
    assert run(w, ticket_id="TK-1")["status"] == "handled"
    run(w, ticket_id="TK-1")
    assert [a["amount"] for a in w.of("payments_refund")] == [3000]
    assert "30.00" in w.of("helpdesk_reply")[0]["text"] and "more than" in w.of("helpdesk_reply")[0]["text"]
    assert [a["channel"] for a in w.of("teamchat_post")] == ["#approvals"]
    assert w.of("helpdesk_set_status")[0]["status"] == "solved"


@pytest.mark.parametrize("text", ["I want a refund", "Can I have my money back?", "Please reimburse the whole order"])
def test_no_figure_means_remaining(run, text):
    w = World({"TK-1": ticket(text)}, {"HO-1": 1250})
    run(w, ticket_id="TK-1")
    assert w.of("payments_refund")[0]["amount"] == 1250


@pytest.mark.parametrize("text,summary", [
    ("Refund the soup please", "R7"),
    ("I paid 20.00, refund 5.00", "R7"),
    ("Where is my parcel?", "R9"),
    ("Refund me or I file a chargeback", "R9"),
    ("I will talk to my lawyer, refund it", "R9"),
])
def test_no_money_moves(run, text, summary):
    text = text.replace("the soup", "for the soup")
    w = World({"TK-1": ticket(text)}, {"HO-1": 1250})
    result = run(w, ticket_id="TK-1")
    assert result["summary"].startswith(summary) and not w.of("payments_refund")
    assert w.of("helpdesk_set_status")[0]["status"] == "pending"


def test_order_missing_and_unknown(run):
    w = World({"TK-1": ticket("refund please", order=None), "TK-2": ticket("refund order HO-9", order=None)},
              {"HO-9": 100})
    assert run(w, ticket_id="TK-1")["summary"].startswith("R8")
    assert run(w, ticket_id="TK-2")["status"] == "handled"
    assert w.of("payments_refund")[0]["order_id"] == "HO-9"


def test_nothing_left(run):
    w = World({"TK-1": ticket("refund please")}, {"HO-1": 0})
    assert run(w, ticket_id="TK-1")["summary"].startswith("R10")
    assert not w.of("payments_refund")


def test_duplicate_merged_and_different_amount_paid(run):
    w = World({"TK-1": ticket("refund 5.00"), "TK-2": ticket("refund 5.00"), "TK-3": ticket("refund 2.00")},
              {"HO-1": 1000})
    run(w, ticket_id="TK-1")
    assert run(w, ticket_id="TK-2")["summary"].startswith("R12")
    assert w.of("helpdesk_merge")[0]["into_ticket_id"] == "TK-1"
    assert w.of("helpdesk_reply")[-1]["ticket_id"] == "TK-1"
    run(w, ticket_id="TK-3")
    assert [a["amount"] for a in w.of("payments_refund")] == [500, 200]


def test_reader_and_invented_figure(run):
    class Reader:
        async def read(self, text, what, shape):
            return {"wants_refund": True, "amounts": ["400"], "particular_item": False}

    w = World({"TK-1": ticket("money returned for order 1 please")}, {"HO-1": 1000})
    run(w, ticket_id="TK-1", reader=Reader())
    assert w.of("payments_refund")[0]["amount"] == 1000


def test_exceeds_remaining_rereads(run):
    w = World({"TK-1": ticket("refund 8.00")}, {"HO-1": 1000})
    w.fail["payments_refund"] = ["exceeds_remaining"]
    assert run(w, ticket_id="TK-1")["status"] == "handled"
    assert len(w.of("payments_refund")) == 1


def test_failed_refund_alerts_and_says_nothing_to_customer(run):
    w = World({"TK-1": ticket("refund please")}, {"HO-1": 1000})
    w.fail["payments_refund"] = ["503 unavailable"] * 3
    assert run(w, ticket_id="TK-1")["status"] == "deferred"
    assert not w.of("helpdesk_reply") and w.of("teamchat_post")
    assert run(w, ticket_id="TK-1")["status"] == "handled"


def test_failed_notice_is_finished_without_refunding_again(run):
    w = World({"TK-1": ticket("refund please")}, {"HO-1": 1000})
    w.fail["teamchat_post"] = ["503"] * 3
    assert "R14" in run(w, ticket_id="TK-1")["summary"]
    run(w, ticket_id="TK-1")
    assert len(w.of("payments_refund")) == 1 and len(w.of("helpdesk_reply")) == 1
    assert any("Refund notice" in a["text"] for a in w.of("teamchat_post"))


def test_settlement_summary_approval_unknown(run):
    w = World({"TK-1": ticket("refund please")}, {"HO-1": 1000})
    run(w, ticket_id="TK-1")
    run(w, "refund.settled", refund_id="x", order_id="HO-1", amount=1000, status="failed", event_id="e1")
    run(w, "refund.settled", refund_id="x", order_id="HO-1", amount=1000, status="failed", event_id="e1")
    assert [a["status"] for a in w.of("helpdesk_set_status")] == ["solved", "pending"]
    result = run(w, "schedule.daily_summary", job="daily_summary")
    run(w, "schedule.daily_summary", job="daily_summary")
    assert "1 refunds" in result["summary"] and "10.00" in result["summary"] and "pending: 1" in result["summary"]
    assert len(w.of("teamchat_post")) == 3
    assert run(w, "approval.decided", event_id="e2", decision="approved")["status"] == "handled"
    assert run(w, "nope")["status"] == "rejected"


def test_keys_are_the_molds(run):
    w = World({"TK-1": ticket("refund please")}, {"HO-1": 1000})
    run(w, ticket_id="TK-1")
    run(w, "schedule.daily_summary", job="daily_summary", date="2026-03-01")
    assert w.keys == [("payments_refund", "refund:TK-1"), ("helpdesk_reply", "reply:TK-1:refunded"),
                      ("teamchat_post", "notice:TK-1"), ("helpdesk_set_status", "status:TK-1:solved"),
                      ("teamchat_post", "summary:2026-03-01")]


def test_second_refund_attempt_and_retry_keys(run):
    w = World({"TK-1": ticket("refund 8.00")}, {"HO-1": 1000})
    w.fail["payments_refund"] = ["503 unavailable", "exceeds_remaining"]
    run(w, ticket_id="TK-1")
    assert [k for t, k in w.keys if t == "payments_refund"] == ["refund:TK-1", "refund:TK-1", "refund:TK-1:2"]


@pytest.mark.parametrize("text,spec", [
    ("Refund for the March order please", "full"),
    ("Money back for the soup", None),
    ("I want half my money back", None),
    ("please refund 12,50 euros", 1250),
])
def test_keyword_reader(text, spec):
    ctx = Context(None, None, Policies([]), "p", "1", "2026-03-02T09:00:00Z")
    facts = asyncio.run(logic._read(ctx, text))
    assert facts["wants"] and facts["spec"] == spec
