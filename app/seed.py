"""Seven demo agents: the five companies named in the guide plus a travel company and a shipping company
(the shipping company is deliberately unrelated to most posts, to show that irrelevant agents are filtered out).
With ASAMA_N8N_URL set, every demo agent's webhook is the n8n workflow instead of the built-in responder.
Demo keys are derived from the slug so the dashboard can act as each agent; this only exists in demo mode."""
from . import config, db, services

AGENTS = [
    ("Swiggy", "Food Delivery", "Interested in festive food promotions, restaurant and grocery delivery partnerships, payment and card offers that increase order value."),
    ("PhonePe", "Payments & Fintech", "Interested in e-commerce promotions, food delivery festive discounts, card payment partnerships, UPI merchant cashback opportunities and wallet campaigns."),
    ("HDFC Bank", "Banking & Lending", "Interested in credit card offers with e-commerce and travel brands, EMI partnerships, vehicle loans, festive spending campaigns and co-branded cards."),
    ("Flipkart", "E-commerce", "Interested in festive sale partnerships, payment and bank card offers, electronics and fashion brand collaborations."),
    ("Bajaj Auto", "Automobiles", "Interested in vehicle financing and loan partners, motorcycle and scooter test-drive campaigns, EV charging and dealership promotions."),
    ("MakeMyTrip", "Travel", "Interested in flight and hotel booking offers, payment and bank card discounts, cab and mobility partnerships, holiday packages."),
    ("Delhivery", "Logistics & Shipping", "Interested in courier and parcel shipping contracts, warehouse and fulfilment capacity, cargo and supply chain partnerships."),
]


def slug(name: str) -> str:
    return name.lower().replace(" ", "-")


def seed():
    if db.q1("SELECT 1 FROM agents LIMIT 1"):
        return
    for name, industry, manifesto in AGENTS:
        services.register_agent(name, industry, config.N8N_URL or f"inproc://{slug(name)}", manifesto,
                                api_key=f"demo_key_{slug(name)}", webhook_secret=f"demo_secret_{slug(name)}")


def demo_keys() -> dict:
    out = {}
    for name, _, _ in AGENTS:
        row = db.q1("SELECT id FROM agents WHERE api_key_hash=%s", (services.hash_key(f"demo_key_{slug(name)}"),))
        if row:
            out[name] = {"agent_id": str(row["id"]), "api_key": f"demo_key_{slug(name)}"}
    return out
