"""The product's decisions, built from mold.md (rule ids R1-R18) and CONTRACT.md.

A ticket goes through two parts. Deciding reads the records and stores a plan (ctx.state "cases"). Doing runs
the plan's steps, each with a key made from business ids, and notes the finished ones, so that a run that
stopped partway finishes only what is missing (R11).
"""

from __future__ import annotations

import asyncio
import re
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from appkit import Context, Delivery
from appkit.world import WorldError

_sleep = asyncio.sleep
_locks: dict[tuple, asyncio.Lock] = {}

# Refusals that trying again cannot change: they have their own rules (R8, R15).
FINAL = re.compile(r"exceeds_remaining|ticket_merged|not[_ ]?found|unknown[_ ](order|ticket)|no such|does not exist", re.I)
UNKNOWN = re.compile(r"not[_ ]?found|unknown|no such|does not exist|404", re.I)
SETTLED = {"settled", "succeeded", "success", "successful", "completed"}


def _lock(*key) -> asyncio.Lock:
    return _locks.setdefault((asyncio.get_running_loop(), *key), asyncio.Lock())


def _result(status: str, summary: str) -> dict:
    return {"status": status, "summary": summary[:2000]}


# ---- world calls (R14) ------------------------------------------------------------------------

def _key(*parts) -> str:
    """The key in the mold's own form (R6, R11, R15, R18), e.g. refund:<ticket_id>. Built from business ids only."""
    return ":".join(str(p) for p in parts)


async def _call(ctx: Context, tool: str, args: dict, key: str | None = None):
    """Tried up to max_attempts times in all, retry_wait_seconds apart, with the same key."""
    policy = ctx.policy
    for attempt in range(1, policy["max_attempts"] + 1):
        try:
            return await ctx.world.call(tool, args, idempotency_key=key)
        except WorldError as e:
            if attempt >= policy["max_attempts"] or FINAL.search(str(e)):
                raise
            await _sleep(policy["retry_wait_seconds"])


async def _post(ctx: Context, channel: str, text: str, key: str) -> None:
    await _call(ctx, "teamchat_post", {"channel": channel, "text": text[:2000]}, key)


# ---- records ----------------------------------------------------------------------------------

def _field(record, *names, nest=("ticket", "payment", "order", "refund")):
    """The first non-empty value under any of the names, at the top level or nested under the record's name."""
    if not isinstance(record, dict):
        return None
    levels = [record] + [record[n] for n in nest if isinstance(record.get(n), dict)]
    for name in names:
        for level in levels:
            value = level.get(name)
            if value not in (None, "", [], {}):
                return value
    return None


def _ident(value) -> str:
    if isinstance(value, dict):
        value = _field(value, "id", "customer_id", "ticket_id", "order_id", nest=())
    return "" if value is None else str(value).strip()


def _text(ticket) -> str:
    value = _field(ticket, "text", "body", "message", "description", "messages")
    if isinstance(value, list):
        value = "\n".join(str(_field(m, "text", "body", "message") or "") if isinstance(m, dict) else str(m)
                          for m in value)
    if isinstance(value, dict):
        value = _field(value, "text", "body", "message")
    subject = _field(ticket, "subject")
    return "\n".join(str(p) for p in (subject, value) if p)


def _minor(value, policy: dict) -> int | None:
    """An amount from a record: integer minor units, or a major-unit string such as "12.50"."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().isdigit():
        return int(value)
    return _figure(str(value), policy)


def _figure(figure: str, policy: dict) -> int | None:
    """R3: a figure as a customer writes it (12.50, 12,50, 1,200) in minor units."""
    s = re.sub(r"[^\d.,]", "", figure).strip(".,")
    if not s:
        return None
    m = re.match(r"^(.*?)[.,](\d{1,2})$", s)
    whole, part = (m.group(1), m.group(2)) if m else (s, "")
    try:
        number = Decimal(re.sub(r"[.,]", "", whole) + ("." + part if part else ""))
    except InvalidOperation:
        return None
    return int((number * policy["minor_units_per_major"]).to_integral_value(ROUND_HALF_UP))


def _money(amount: int, policy: dict, currency: str = "") -> str:
    text = f"{Decimal(amount) / policy['minor_units_per_major']:.{policy['decimal_places']}f}"
    return f"{text} {currency}" if currency else text


# ---- reading the customer's text (R2, R3, R9) -------------------------------------------------

_NUMBER = r"\d+(?:[.,]\d{3})*(?:[.,]\d{1,2})?"
_CUR = r"(?:€|\$|£|\b(?:eur|euros?|usd|dollars?|gbp|pounds?|quid|bucks)\b)"
_AMOUNTS = [
    rf"{_CUR}\s*({_NUMBER})",
    rf"(?<![\w.,-])({_NUMBER})\s*{_CUR}",
    r"(?<![\w.,/-])(\d+[.,]\d{2})(?![\w/-]|[.,]\d)",
    rf"\b(?:refund(?: of)?|back|reimburse(?: me)?)\s+({_NUMBER})(?![\w/-]|[.,]\d|\s*(?:items?|meals?|days?|weeks?|times?)\b)",
]
_REFUND = re.compile(r"refund|money\s+back|reimburs|repay|pay\s+(?:me|us|it)\s+back|(?:want|need|return|send)\b.{0,20}\b"
                     r"(?:my|our|the)\s+(?:money|payment)|compensat|(?:give|pay)\b.{0,25}\bback\b", re.I)
_NO_REFUND = re.compile(r"(?:(?:do not|don'?t|not)\s+(?:want|need|asking for|looking for)|no need for)\s+"
                        r"(?:a\s+|any\s+)?(?:refund|money back)", re.I)
_DISPUTE = re.compile(r"charge[\s-]?back|disput\w*\b.{0,40}\b(?:bank|card|charge|payment)|(?:bank|card (?:company|issuer))\b"
                      r".{0,40}\bdisput|lawyer|solicitor|attorney|\blegal\b|\bcourt\b|\bsue\b|\bsuing\b|small claims|"
                      r"trading standards|ombudsman", re.I)
_WHOLE = re.compile(r"\b(?:whole|entire|everything|all of it|in full|full refund|full amount|"
                    r"all (?:of )?(?:my|the) (?:money|order|payment))\b", re.I)
_PART = re.compile(r"\b(?:half|partial\w*|part of|portion|some of|one of|items?|only the|just the|"
                   r"for the (?!(?:\w+\s+)?(?:order|money|purchase|payment|box|delivery|amount)\b)\w+)", re.I)
_ORDER_ID = re.compile(r"\b[A-Z]{1,6}-\d+\b")


def _figures(text: str, policy: dict) -> list[int]:
    found = {_figure(m.group(1), policy) for p in _AMOUNTS for m in re.finditer(p, text, re.I)}
    return sorted(a for a in found if a)


def _order_ids(text: str, ticket_id: str) -> list[str]:
    found = _ORDER_ID.findall(text)
    found += re.findall(r"\border\s*(?:number|no\.?|id|ref(?:erence)?)?\s*[:#]?\s*([A-Za-z]*-?\d[\w-]*)(?![.,]\d)", text, re.I)
    out = []
    for o in found:
        if o != ticket_id and not o.startswith(("TK-", "TICKET-")) and o not in out:
            out.append(o)
    return out


def keyword_facts(text: str, policy: dict) -> dict:
    """The backup reader, in the shape the model is asked for."""
    whole = bool(_WHOLE.search(text))
    return {
        "wants_refund": bool(_REFUND.search(text)) and not _NO_REFUND.search(text),
        "chargeback_or_legal": bool(_DISPUTE.search(text)),
        "whole_order": whole,
        "particular_item": not whole and bool(_PART.search(text)),
        "amounts": [_money(a, policy) for a in _figures(text, policy)],
        "order_ids": [],
    }


_SHAPE = {"type": "object", "properties": {
    "wants_refund": {"type": "boolean"}, "chargeback_or_legal": {"type": "boolean"},
    "whole_order": {"type": "boolean"}, "particular_item": {"type": "boolean"},
    "amounts": {"type": "array", "items": {"type": "string"}},
    "order_ids": {"type": "array", "items": {"type": "string"}}}}

_WHAT = ("A customer of a shop wrote to the help desk. wants_refund: do they ask for money back? "
         "chargeback_or_legal: do they mention a chargeback, a bank dispute or legal action? whole_order: do they ask "
         "for the whole order or all their money? particular_item: do they ask for money back for only a particular "
         "item or part of the order? amounts: each money figure they write (not quantities, dates or ids), in digits. "
         "order_ids: order numbers written in the message.")


async def _read(ctx: Context, text: str) -> dict:
    """{"wants", "dispute", "spec", "order_ids"}; spec is "full", an amount in minor units, or None (unknown)."""
    policy = ctx.policy
    facts = keyword_facts(text, policy)
    told = await ctx.read(text, what=_WHAT, shape=_SHAPE) if text.strip() else None
    if told is not None:
        facts.update({k: v for k, v in told.items() if v is not None and k in facts})
    amounts = {a for a in (_figure(str(f), policy) for f in facts["amounts"]) if a}
    if told is not None and re.search(r"\d", text):   # a figure the customer did not write counts for nothing
        amounts &= {_figure(n, policy) for n in re.findall(_NUMBER, text)}
    if len(amounts) == 1:
        spec = amounts.pop()
    elif amounts or (facts["particular_item"] and not facts["whole_order"]):
        spec = None
    else:
        spec = "full"
    written = [o for o in facts["order_ids"] if isinstance(o, str) and o and o in text]
    return {"wants": bool(facts["wants_refund"]), "spec": spec, "order_ids": written,
            "dispute": bool(facts["chargeback_or_legal"] or _DISPUTE.search(text))}


# ---- deciding ---------------------------------------------------------------------------------

async def _money_of(ctx: Context, order_id: str) -> dict | None:
    """payments_get as {"remaining", "currency"}; None when the service does not know the order (R8)."""
    try:
        record = await _call(ctx, "payments_get", {"order_id": order_id})
    except WorldError as e:
        if UNKNOWN.search(str(e)):
            return None
        raise
    policy = ctx.policy
    remaining = _minor(_field(record, "remaining", "remaining_minor", "remaining_amount"), policy)
    if remaining is None:
        paid = _minor(_field(record, "paid", "paid_minor"), policy)
        if paid is None:
            return None
        remaining = paid - sum(_minor(_field(record, n, n + "_minor"), policy) or 0
                               for n in ("refunded", "credited"))
    return {"remaining": max(remaining, 0), "currency": str(_field(record, "currency") or "")}


def _order_key(ticket_id: str, ticket: dict) -> tuple:
    created = str(_field(ticket, "created_at", "created", "opened_at") or "")
    return created, [int(p) if p.isdigit() else p for p in re.split(r"(\d+)", ticket_id)]


def _ids(found) -> list[str]:
    if isinstance(found, dict):
        found = _field(found, "ticket_ids", "tickets", "ids", "results", "matches", nest=()) or []
    return [i for i in (_ident(x) for x in found if x) if i] if isinstance(found, list) else []


def _same(spec, other: dict) -> bool:
    return spec == other.get("spec") or (isinstance(spec, int) and spec == other.get("requested"))


async def _duplicate_of(ctx: Context, ticket_id: str, ticket: dict, order_id: str, customer: str, spec) -> str | None:
    """R12: the earliest other ticket from this customer asking for the same order and amount."""
    mine = _order_key(ticket_id, ticket)
    matches = []
    for other_id in _ids(await _call(ctx, "helpdesk_search", {"query": order_id})):
        if other_id == ticket_id:
            continue
        case = ctx.state.get("cases", other_id)
        if case and "outcome" in case:
            # already handled here: a refund made for it counts, whatever the ids say
            if (case.get("order_id") == order_id and case.get("customer") == customer and _same(spec, case)
                    and case["outcome"] in ("refund", "human", "nothing_left")):
                if case["outcome"] == "refund" or _order_key(other_id, {}) < _order_key(ticket_id, {}):
                    matches.append((_order_key(other_id, case), other_id))
            continue
        other = await _call(ctx, "helpdesk_get_ticket", {"ticket_id": other_id})
        key = _order_key(other_id, other)
        if key >= mine or not customer or _ident(_field(other, "customer", "customer_id")) != customer:
            continue
        other_order = _ident(_field(other, "order_id", "order"))
        if other_order and other_order != order_id:
            continue
        facts = await _read(ctx, _text(other))
        if facts["wants"] and facts["spec"] == spec and not facts["dispute"]:
            matches.append((key, other_id))
    return min(matches)[1] if matches else None


async def _decide(ctx: Context, d: Delivery, ticket_id: str, ticket: dict) -> dict:
    """The plan for a ticket, in rule order: R9, R8, R12, R10, R7, R4."""
    text = _text(ticket)
    facts = await _read(ctx, text)
    customer = _ident(_field(ticket, "customer", "customer_id"))
    own = _ident(_field(ticket, "order_id", "order")) or _ident(d.payload.get("order_id"))
    plan = {"customer": customer, "order_id": own, "spec": facts["spec"], "opened": d.virtual_now}
    if facts["dispute"] or not facts["wants"]:
        return {**plan, "outcome": "human",
                "reason": "chargeback or legal action mentioned" if facts["dispute"] else "no refund is asked for"}

    candidates = [own] if own else list(dict.fromkeys(facts["order_ids"] + _order_ids(text, ticket_id)))
    money, order_id = None, ""
    for candidate in candidates:
        money = await _money_of(ctx, candidate)
        if money is not None:
            order_id = candidate
            break
    if money is None:
        return {**plan, "outcome": "ask_order",
                "reason": f"order {own} is not known to payments" if own else "no known order id"}

    plan.update(order_id=order_id, currency=money["currency"])
    spec = facts["spec"]
    if spec is not None:
        target = await _duplicate_of(ctx, ticket_id, ticket, order_id, customer, spec)
        if target:
            return {**plan, "outcome": "duplicate", "target": target}
    if money["remaining"] <= 0:
        return {**plan, "outcome": "nothing_left"}
    if spec is None:
        return {**plan, "outcome": "ask_amount"}
    requested = money["remaining"] if spec == "full" else spec
    return {**plan, "outcome": "refund", "requested": requested,
            "amount": min(requested, money["remaining"]), "attempt": 1}


# ---- doing ------------------------------------------------------------------------------------

def _save(ctx: Context, ticket_id: str, case: dict) -> None:
    ctx.state.put("cases", ticket_id, case)


async def _step(ctx: Context, ticket_id: str, case: dict, name: str, action, failures: list) -> None:
    """Run one step once; a refused step is noted and the others still run (CONTRACT rule 10)."""
    if name in case.setdefault("done", []):
        return
    try:
        await action()
    except WorldError as e:
        failures.append(f"{name}: {e}")
        return
    case["done"].append(name)
    _save(ctx, ticket_id, case)


async def _merged_into(ctx: Context, ticket_id: str) -> str:
    return _ident(_field(await _call(ctx, "helpdesk_get_ticket", {"ticket_id": ticket_id}), "merged_into"))


async def _reply(ctx: Context, ticket_id: str, case: dict, outcome: str, text: str, on: str | None = None) -> None:
    target = on or ticket_id
    try:
        await _call(ctx, "helpdesk_reply", {"ticket_id": target, "text": text}, _key("reply", ticket_id, outcome))
    except WorldError as e:
        if "ticket_merged" not in str(e):
            raise
        into = await _merged_into(ctx, target)   # R15
        if not into:
            raise
        await _call(ctx, "helpdesk_reply", {"ticket_id": into, "text": text},
                    _key("reply", ticket_id, outcome, into))
        case["moved_to"] = into


async def _set_status(ctx: Context, ticket_id: str, status: str, *, on: str | None = None, extra: tuple = ()) -> None:
    ctx.state.put("waiting", ticket_id, status == "pending")
    await _call(ctx, "helpdesk_set_status", {"ticket_id": on or ticket_id, "status": status},
                _key("status", ticket_id, status, *extra))
    ctx.state.claim("statuses", _key(ticket_id, status))


async def _alert(ctx: Context, ticket_id: str, error: str) -> None:
    """R14: tell a person and leave the ticket pending, as far as those services work."""
    try:
        await _post(ctx, ctx.policy["human_channel"], f"Ticket {ticket_id} needs a person: a step failed. {error}",
                    _key("alert", ticket_id))
    except WorldError:
        pass
    try:
        await _set_status(ctx, ticket_id, "pending")
    except WorldError:
        pass


async def _pay(ctx: Context, ticket_id: str, case: dict) -> None:
    """R4 and R15. The amount is stored before the call, so a rerun sends the same refund under the same key."""
    reread = 0
    while "refund_id" not in case:
        attempt = case["attempt"]
        key = _key("refund", ticket_id) if attempt == 1 else _key("refund", ticket_id, attempt)
        _save(ctx, ticket_id, case)
        try:
            answer = await _call(ctx, "payments_refund", {
                "order_id": case["order_id"], "amount": case["amount"],
                "reason": f"Customer refund request on ticket {ticket_id}"}, key)
        except WorldError as e:
            if "exceeds_remaining" not in str(e) or reread >= ctx.policy["exceeds_remaining_rereads"]:
                raise
            reread += 1
            money = await _money_of(ctx, case["order_id"])
            if money is None:
                raise
            if money["remaining"] <= 0:
                case["outcome"] = "nothing_left"
                _save(ctx, ticket_id, case)
                return
            case.update(amount=min(case["requested"], money["remaining"]), attempt=attempt + 1)
            continue
        case["refund_id"] = _ident(_field(answer, "refund_id", "id"))
        _save(ctx, ticket_id, case)
        record = {"ticket_id": ticket_id, "order_id": case["order_id"], "amount": case["amount"]}
        ctx.state.claim("ledger", ticket_id, record)
        if case["refund_id"]:
            ctx.state.put("refunds", case["refund_id"], record)


async def _execute(ctx: Context, ticket_id: str, case: dict) -> dict:
    policy, failures = ctx.policy, []
    order = case.get("order_id")

    async def step(name, action):
        await _step(ctx, ticket_id, case, name, action, failures)

    if case["outcome"] == "refund":
        try:
            await _pay(ctx, ticket_id, case)
        except WorldError as e:
            await _alert(ctx, ticket_id, f"Refund of order {order} was not confirmed: {e}")
            return _result("deferred", f"R14: refund on order {order} failed ({e}); person alerted, ticket pending.")

    outcome = case["outcome"]
    if outcome == "refund":
        amount = _money(case["amount"], policy, case.get("currency", ""))
        note = (" Your request was more than what was left on the order, so we refunded what was left."
                if case["amount"] < case["requested"] else "")
        await step("reply", lambda: _reply(
            ctx, ticket_id, case, "refunded",
            f"We have refunded {amount} for order {order}. It has been sent to the original card and may take "
            f"some time to arrive.{note}"))
        if policy["refund_notices_per_refund"]:
            await step("notice", lambda: _post(
                ctx, policy["refund_notice_channel"],
                f"Refund notice: ticket {ticket_id}, order {order}, amount {amount}, refund id {case['refund_id']}.",
                _key("notice", ticket_id)))
        status = "pending" if ctx.state.get("failed_refunds", case["refund_id"]) else "solved"
        if not failures:
            await step("status", lambda: _set_status(ctx, ticket_id, status, on=case.get("moved_to")))
        result = _result("handled", f"R4/R6/R13: refunded {amount} on order {order} (refund {case['refund_id']}).")
    elif outcome == "nothing_left":
        await step("reply", lambda: _reply(ctx, ticket_id, case, "nothing_left",
                                           f"Order {order} has no amount left to refund."))
        if not failures:
            await step("status", lambda: _set_status(ctx, ticket_id, "solved", on=case.get("moved_to")))
        result = _result("handled", f"R10: nothing left to refund on order {order}.")
    elif outcome == "duplicate":
        target = case["target"]

        async def merge():
            if await _merged_into(ctx, ticket_id):
                return
            await _call(ctx, "helpdesk_merge", {"ticket_id": ticket_id, "into_ticket_id": target},
                        _key("merge", ticket_id))

        await step("merge", merge)
        await step("reply", lambda: _reply(
            ctx, ticket_id, case, "duplicate",
            f"We received the same request for order {order} twice. We are handling it here, on one ticket.",
            on=target))
        result = _result("handled", f"R12: same request as ticket {target} for order {order}; merged, no second refund.")
    else:
        if outcome == "ask_amount":
            text = f"How much would you like us to refund for order {order}? Please reply with the amount."
            result = _result("deferred", f"R7: amount unclear for order {order}; asked the customer.")
        elif outcome == "ask_order":
            text = "Please send us your order number so that we can look at your refund."
            result = _result("deferred", f"R8: {case['reason']}; asked for the order number.")
        else:
            text = "Thank you for your message. A person will look at it."
            result = _result("deferred", f"R9: {case['reason']}; handed to a person.")
        if outcome != "ask_amount":
            await step("handoff", lambda: _post(ctx, policy["human_channel"],
                                                f"Ticket {ticket_id} needs a person: {case['reason']}.",
                                                _key("handoff", ticket_id)))
        await step("reply", lambda: _reply(ctx, ticket_id, case, outcome, text))
        await step("status", lambda: _set_status(ctx, ticket_id, "pending", on=case.get("moved_to")))

    if failures:
        error = "; ".join(failures)
        await _alert(ctx, ticket_id, error)
        return _result(result["status"], f"{result['summary']} R14: failed: {error}")
    ctx.state.put("decisions", ticket_id, result)
    return result


# ---- deliveries -------------------------------------------------------------------------------

async def _ticket(d: Delivery, ctx: Context) -> dict:
    ticket_id = _ident(d.payload.get("ticket_id") or d.payload.get("id"))
    if not ticket_id:
        return _result("rejected", "R1: ticket.created without a ticket_id.")
    async with _lock("ticket", ticket_id):
        if (stored := ctx.state.get("decisions", ticket_id)) is not None:
            return stored
        case = ctx.state.get("cases", ticket_id)
        try:
            if case is None:
                ticket = await _call(ctx, "helpdesk_get_ticket", {"ticket_id": ticket_id})
                order = _ident(_field(ticket, "order_id", "order")) or _ident(d.payload.get("order_id"))
                # one order at a time, so two tickets about it cannot both be paid before either is recorded
                async with _lock("order", order or ticket_id):
                    case = await _decide(ctx, d, ticket_id, ticket)
                    _save(ctx, ticket_id, case)
                    return await _execute(ctx, ticket_id, case)
            async with _lock("order", case.get("order_id") or ticket_id):
                return await _execute(ctx, ticket_id, case)
        except WorldError as e:
            await _alert(ctx, ticket_id, str(e))
            return _result("deferred", f"R14: {e}; person alerted, ticket pending, no money moved.")


async def _settled(d: Delivery, ctx: Context) -> dict:
    p = d.payload
    refund_id, order_id = _ident(p.get("refund_id")), _ident(p.get("order_id"))
    event_id = _ident(p.get("event_id")) or f"settled:{refund_id}:{p.get('status')}"
    async with _lock("event", event_id):
        if ctx.state.get("events", event_id) is not None:
            return _result("handled", f"R16: event {event_id} was already recorded.")
        status = str(p.get("status") or "").strip().lower()
        if status in SETTLED:
            ctx.state.claim("events", event_id)
            return _result("handled", f"R16: refund {refund_id} settled; recorded.")
        ctx.state.put("failed_refunds", refund_id, True)
        record = ctx.state.get("refunds", refund_id) or {}
        tickets = [record["ticket_id"]] if record else [
            t for t, r in ctx.state.items("ledger") if order_id and r["order_id"] == order_id]
        order_id = order_id or record.get("order_id", "")
        amount = _minor(p.get("amount"), ctx.policy)
        shown = "unknown" if amount is None else _money(amount, ctx.policy)
        failures = []
        try:
            await _post(ctx, ctx.policy["human_channel"],
                        f"Refund {refund_id} for order {order_id}, amount {shown}, has status "
                        f"'{status or 'missing'}'. A person needs to look; it was not refunded again.",
                        _key("settle-alert", refund_id or event_id))
        except WorldError as e:
            failures.append(str(e))
        for ticket_id in tickets:
            try:
                # if status:<ticket>:pending was used before, the same key would change nothing now
                used = ctx.state.get("statuses", _key(ticket_id, "pending"))
                await _set_status(ctx, ticket_id, "pending", extra=("settlement",) if used else ())
            except WorldError as e:
                failures.append(str(e))
        if failures:
            return _result("deferred", f"R16/R14: refund {refund_id} did not settle; failed: {'; '.join(failures)}")
        ctx.state.claim("events", event_id)
        return _result("handled", f"R16: refund {refund_id} did not settle; person told, ticket pending.")


async def _approval(d: Delivery, ctx: Context) -> dict:
    event_id = _ident(d.payload.get("event_id")) or f"approval:{_ident(d.payload.get('approval_id'))}"
    ctx.state.claim("events", event_id)
    return _result("handled", "R17: the app requests no approvals; recorded, no money moved.")


async def _summary(d: Delivery, ctx: Context) -> dict:
    date = str(d.payload.get("date") or d.virtual_now[:10])
    async with _lock("summary"):
        if (stored := ctx.state.get("decisions", f"summary:{date}")) is not None:
            return stored
        policy = ctx.policy
        snapshot = ctx.state.get("summaries", date)
        if snapshot is None:
            new = {t: r for t, r in ctx.state.items("ledger") if ctx.state.get("summarized", t) is None}
            snapshot = {"tickets": list(new), "total": sum(r["amount"] for r in new.values()),
                        "pending": sum(1 for _, waiting in ctx.state.items("waiting") if waiting)}
            ctx.state.put("summaries", date, snapshot)
        text = (f"Daily summary {date}: {len(snapshot['tickets'])} refunds since the previous summary, total "
                f"{_money(snapshot['total'], policy)}. Tickets waiting as pending: {snapshot['pending']}.")
        try:
            if policy["summaries_per_date"]:
                await _post(ctx, policy["summary_channel"], text, _key("summary", date))
        except WorldError as e:
            return _result("deferred", f"R18/R14: the summary for {date} could not be posted: {e}")
        for ticket_id in snapshot["tickets"]:
            ctx.state.claim("summarized", ticket_id, date)
        result = _result("handled", f"R18: {text}")
        ctx.state.put("decisions", f"summary:{date}", result)
        return result


HANDLERS = {"ticket.created": _ticket, "refund.settled": _settled, "approval.decided": _approval,
            "schedule.daily_summary": _summary}


async def handle(d: Delivery, ctx: Context) -> dict:
    handler = HANDLERS.get(d.kind)
    if handler is None:
        return _result("rejected", f"unknown delivery kind: {d.kind}")
    return await handler(d, ctx)
