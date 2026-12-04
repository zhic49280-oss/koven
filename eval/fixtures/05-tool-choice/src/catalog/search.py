"""目录搜索。"""

from src.catalog.items import ITEMS


def search_items(keyword):
    return [name for name in ITEMS if keyword.lower() in name.lower()]
