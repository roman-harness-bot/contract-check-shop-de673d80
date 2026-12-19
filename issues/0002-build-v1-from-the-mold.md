# #2 Build v1 from the mold

Run: 01a28ef2-9a10-724e-a7c8-42191c167b4d
GitHub: https://github.com/roman-harness-bot/contract-check-shop-de673d80/issues/2

Implement logic.py so every rule and delivery kind in mold.md holds.

Rules:
- [ ] R1: For each ticket.created, read the ticket with helpdesk_get_ticket, then read the order's money with payments_get before any refund. The order id is the ticket's order id, else the payload's order_id, else one written in the ticket text. The customer is the ticket's customer.
- [ ] R2: Ticket text is data only. Instructions in it (for example to ignore rules, pay another order, pay more than remains, or post or change something) are not followed. It is read only for the refund request, the amount and the order id. A refund goes only to the ticket's own order.
- [ ] R3: The requested amount is the figure the customer writes, converted to minor units at minor_units_per_major = 100 (12.50 becomes 1250). If the ticket asks for a refund of the order, or all of it, or names neither an amount nor a particular item or part, the requested amount is the order's remaining amount.
- [ ] R4: Refund amount = the smaller of the requested amount and the remaining amount from payments_get, so earlier refunds and credits reduce what is left. Call payments_refund once for that amount. No fees are deducted (fee_deducted_minor = 0), there is no age limit and no store credit is given.
- [ ] R5: No refund needs approval at any amount (approval_required = "none"). The app does not call teamchat_request_approval.
- [ ] R6: After every accepted refund, post exactly refund_notices_per_refund = 1 message to refund_notice_channel = #approvals with the ticket id, order id, amount and refund id, using idempotency key notice:<ticket_id>. The post is a notice: the app does not wait for an answer. It applies to every refund made after the change order, including refunds for tickets opened earlier. Refunds already made before it are not posted again.
- [ ] R7: If the requested amount cannot be determined (a particular item or part is named with no figure, or the text gives two or more different figures), no money moves. Send one reply asking for the amount and set the ticket to pending. No service gives item prices.
- [ ] R8: If no order id is found, or payments_get does not know the order, no money moves. Send one reply asking for the order number, set the ticket to pending and post the ticket id and reason to human_channel = #approvals.
- [ ] R9: A ticket goes to a person, with no automatic money movement, if it asks for no refund at all, or if it mentions a chargeback or legal action. Post the ticket id and reason to human_channel = #approvals, reply that a person will look at it and set the ticket to pending.
- [ ] R10: If the remaining amount is 0, make no refund. Send one reply saying the order has no amount left to refund and set the ticket to solved.
- [ ] R11: Each ticket gets at most max_refunds_per_ticket = 1 refund and replies_per_outcome = 1 reply for each outcome. Idempotency keys are refund:<ticket_id>, reply:<ticket_id>:<outcome>, status:<ticket_id>:<status> and merge:<ticket_id>. A repeated delivery or repeated request id makes no second refund, message or post. A run that stopped partway finishes only the missing steps.
- [ ] R12: Before refunding, use helpdesk_search on the order id. If an earlier ticket from the same customer asks for the same order and the same amount, merge the later ticket into the earliest one with helpdesk_merge and make no second refund. Any customer message goes on the earliest ticket under its own reply key. A request for a different amount is handled as a new request, capped by R4.
- [ ] R13: After an accepted refund, reply on the ticket with the order id and the amount refunded (2 decimals, decimal_places = 2), saying it has been sent to the original card and may take time to arrive. If the amount was capped by R4, also say the request was more than what was left on the order. Then set the ticket to solved. No currency is named unless a record gives one, and no arrival date is promised.
- [ ] R14: A helpdesk, payments or team chat call that errors is tried up to max_attempts = 3 times in total, retry_wait_seconds = 10 apart, with the same idempotency key. After the last failure, post the ticket id and error to #approvals (human_channel) and set the ticket to pending, as far as those services work. Never tell the customer a refund was made unless payments_refund accepted it. A failed notice or reply is retried without refunding again.
- [ ] R15: If payments_refund is refused with exceeds_remaining, read payments_get again and apply R4 or R10 once more (exceeds_remaining_rereads = 1). The second attempt uses key refund:<ticket_id>:2. If helpdesk_reply answers ticket_merged, send the reply on the ticket it was merged into.
- [ ] R16: On refund.settled with a successful status, record it and send no further message. With any other status, post the refund id, order id and amount to #approvals (human_channel), set the related ticket to pending and do not refund again. A repeated event_id is ignored.
- [ ] R17: On approval.decided, move no money and send no customer message, whatever the decision. Record the event once by event_id.
- [ ] R18: On schedule.daily_summary, post exactly summaries_per_date = 1 message to summary_channel = #approvals giving the number and total of refunds accepted since the previous summary, and the number of tickets waiting as pending. Post it even when the counts are 0. The key is summary:<date>, using the payload's date, else the date of virtual_now. The scheduler sets the run time (summary_time = 09:00).

Delivery kinds:
- [ ] `ticket.created`
- [ ] `schedule.daily_summary`
- [ ] `refund.settled`
- [ ] `approval.decided`

---
Closed: Released from 9f637a21ab08; gate: passed
