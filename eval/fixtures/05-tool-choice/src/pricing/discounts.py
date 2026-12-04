"""折扣计算。"""


def compute_discount(amount, percent):
    return round(amount * percent / 100.0, 2)
