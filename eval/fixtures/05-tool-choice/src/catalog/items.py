"""商品目录。"""

ITEMS = {"basic": 10, "pro": 30}


def lookup_item(plan):
    return ITEMS.get(plan)
