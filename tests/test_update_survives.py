"""Whatever fails while the app is replaced, a version that starts is there afterwards: with the real uv."""

from fake_index import index  # noqa: F401  (a fixture)
from fake_releases import HAVE, NEW, fake  # noqa: F401  (a fixture)

from rdp_kit_client import updates


def test_pypi_is_ahead_of_github(index):  # noqa: F811
    index.publish(HAVE)
    index.install(HAVE)
    index.publish(NEW)
    index.publish("20261229.11")
    index.releases.pop(0)
    done = index.run("update")
    assert done.returncode == 0 and index.version() == NEW, done.stdout
