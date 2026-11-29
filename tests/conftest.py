import pytest


@pytest.fixture(scope="session")
def dev1():
    from lgc.lab.run import bundle

    return bundle("dev", 1)
