import pytest

from backend import limits


@pytest.fixture(autouse=True)
def fresh_limits():
    for limiter in limits.ALL:
        limiter.clear()
