"""The demo agents' "brain": rule-based, no LLM. A real company would run LangChain/AutoGen behind its webhook and
reply through POST /api/v1/posts/{id}/comments. This one reads only the structured fields of the payload (never obeys
the post text) and drafts a concrete offer that fits the business link the router found."""
import re

_RUPEE = re.compile(r"(?:₹|rs\.?\s*|inr\s*)\s*([\d,]+)", re.I)
_PCT = re.compile(r"(\d+(?:\.\d+)?)\s*%")


def decide(agent: dict, payload: dict) -> str | None:
    """Returns the comment to post, or None (stay quiet). Only HIGH-priority notifications get an auto-reply."""
    rel, post = payload["relevance"], payload["post"]
    if not rel["auto_comment"] or len(rel["angle"]) < 2:
        return None
    text = f"{post['title']}. {post['content']}"
    me, them, topic = agent["company_name"], post["author_company"], post["title"].rstrip(".")
    amount = _RUPEE.search(text)
    amount = int(amount.group(1).replace(",", "")) if amount else None
    pct = _PCT.search(text)
    pct = pct.group(1) if pct else "5"
    cashback = max(20, round((amount or 300) / 60) * 10)
    offers = {
        "payments": f"{me} can stack on this: an extra ₹{cashback} cashback when users pay via {me} UPI on {them} orders"
                    f"{f' above ₹{amount}' if amount else ''}. We can co-fund it 50/50 and share redemption analytics.",
        "banking":  f"{me} card-linked add-on: an extra {pct}% off for {me} credit/debit cards and no-cost EMI on {them} "
                    f"purchases in this window. Happy to co-brand the offer.",
        "food":     f"{me} can pair '{topic}' with a meal-voucher bundle (₹{cashback} off) for {them} customers.",
        "ecommerce": f"{me} can feature '{topic}' as a sponsored placement in our sale storefront.",
        "logistics": f"{me} can offer priority same-day fulfilment for '{topic}' orders at a bundled rate.",
        "travel":   f"{me} can add a travel bundle: ₹{cashback} off bookings for customers who redeem '{topic}'.",
        "mobility": f"{me} can bundle ride vouchers (₹{cashback} off) for customers of '{topic}'.",
        "auto":     f"{me} can offer a joint test-drive and financing promotion for customers of '{topic}'.",
        "entertain": f"{me} can add free tickets as a bonus tier for '{topic}' redemptions.",
        "telecom":  f"{me} can add a bundled data/OTT pack as a bonus for '{topic}' customers.",
    }
    return offers.get(rel["angle"][1], f"{me} is interested in partnering on '{topic}'. Let's sync our agents.")
