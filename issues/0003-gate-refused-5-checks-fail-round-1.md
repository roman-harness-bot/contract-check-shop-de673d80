# #3 Gate refused: 5 checks fail (round 1)

Run: 01a28ef2-9a10-724e-a7c8-42191c167b4d
GitHub: https://github.com/roman-harness-bot/contract-check-shop-de673d80/issues/3

5 of 39 acceptance checks failed.

- Rule R6,R11: An accepted refund is posted once in #approvals with ticket, order and refund ids
  - trial 1: expected a call to payments_refund with {"order_id": "ORD-4113", "amount": 475, "idempotency_key": "refund:T-3113"}; got [{"order_id": "ORD-4113", "amount": 475, "reason": "Customer refund request on ticket T-3113"}]
  - trial 1: expected a call to teamchat_post with {"channel": "#approvals", "idempotency_key": "notice:T-3113"}; got [{"channel": "#approvals", "text": "Refund notice: ticket T-3113, order ORD-4113, amount 4.75, refund id RF-7113."}]
  - the app answered: [{"status": "handled", "summary": "R4/R6/R13: refunded 4.75 on order ORD-4113 (refund RF-7113)."}]
- Rule R14: The refund call fails once with a retryable error, then succeeds under the same key
  - trial 1: expected a call to payments_refund with {"order_id": "ORD-4131", "amount": 1640, "idempotency_key": "refund:T-3131"}; got [{"order_id": "ORD-4131", "amount": 1640, "reason": "Customer refund request on ticket T-3131"}, {"order_id": "ORD-4131", "amount": 1640, "reason": "Customer refund request on ticket T-3131"}]
  - the app answered: [{"status": "handled", "summary": "R4/R6/R13: refunded 16.40 on order ORD-4131 (refund RF-7131)."}]
- Rule R15,R4: Refused as above the remaining amount: read again and refund the new remaining amount
  - trial 1: expected a call to payments_refund with {"order_id": "ORD-4134", "amount": 3000, "idempotency_key": "refund:T-3134:2"}; got [{"order_id": "ORD-4134", "amount": 5000, "reason": "Customer refund request on ticket T-3134"}, {"order_id": "ORD-4134", "amount": 3000, "reason": "Customer refund request on ticket T-3134"}]
  - the app answered: [{"status": "handled", "summary": "R4/R6/R13: refunded 30.00 on order ORD-4134 (refund RF-7134)."}]
- Rule R18: The daily summary is posted once for the date, even with nothing to report and a repeated run
  - trial 1: expected a call to teamchat_post with {"channel": "#approvals", "idempotency_key": "summary:2026-12-15"}; got [{"channel": "#approvals", "text": "Daily summary 2026-12-15: 0 refunds since the previous summary, total 0.00. Tickets waiting as pending: 0."}]
  - the app answered: [{"status": "handled", "summary": "R18: Daily summary 2026-12-15: 0 refunds since the previous summary, total 0.00. Tickets waiting as pending: 0."}, {"status": "handled", "summary": "R18: Daily summary 2026-12-15: 0 refunds since the previous summary, total 0.00. Tickets waiting as pending: 0."}]
- Rule R18: The daily summary uses the date in the payload, not the current date
  - trial 1: expected a call to teamchat_post with {"channel": "#approvals", "idempotency_key": "summary:2026-12-16"}; got [{"channel": "#approvals", "text": "Daily summary 2026-12-16: 0 refunds since the previous summary, total 0.00. Tickets waiting as pending: 0."}]
  - the app answered: [{"status": "handled", "summary": "R18: Daily summary 2026-12-16: 0 refunds since the previous summary, total 0.00. Tickets waiting as pending: 0."}]

---
Closed: The gate passed on 9f637a21ab08: 39/39 checks.
