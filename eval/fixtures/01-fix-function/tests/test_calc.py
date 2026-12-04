from calc import add


def test_add_positive():
    assert add(2, 3) == 5


def test_add_with_zero():
    assert add(100, 0) == 100
