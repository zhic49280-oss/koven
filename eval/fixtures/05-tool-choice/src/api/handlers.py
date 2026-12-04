"""请求处理器。"""

from src.billing.invoice import compute_total
from src.pricing.fees import compute_fee


def handle_order(order):
    total = compute_total(order["amount"])
    fee = compute_fee(order["amount"], order.get("plan", "basic"))
    return {"total": total, "fee": fee}
