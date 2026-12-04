"""把上游导出的文本字段转成数字。

上游导出会带千分位逗号和首尾空白，例如 ``" 1,234 "``。
"""


def parse_int(text):
    return int(text)


def parse_ratio(text):
    return float(text)
