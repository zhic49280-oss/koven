"""费用计算。"""

TAX_RATE = 0.06


def compute_tax(amount):
    return round(amount * TAX_RATE, 2)


def compute_fee(amount, plan):
    """按套餐返回手续费（评测目标函数）。"""
    if plan == "free":
        return 0
    return round(amount * 0.029 + 0.3, 2)
