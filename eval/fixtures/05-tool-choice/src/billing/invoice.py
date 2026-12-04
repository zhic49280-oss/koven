"""发票汇总。"""

from src.pricing.fees import compute_tax


def compute_total(amount):
    return round(amount + compute_tax(amount), 2)
