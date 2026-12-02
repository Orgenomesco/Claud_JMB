import pytest

from tests.helpers import make_cal


@pytest.fixture
def cal():
    return make_cal()
