"""退款处理。"""


def compute_refund(amount, reason="customer_request"):
    if reason == "fraud":
        return amount
    return amount
