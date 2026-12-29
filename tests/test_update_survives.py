"""Whatever fails while the app is replaced, a version that starts is there afterwards: with the real uv."""

import os
import shutil
import signal
import subprocess

import pytest
from fake_index import index  # noqa: F401  (a fixture)
from fake_releases import HAVE, NEW, fake  # noqa: F401  (a fixture)
from test_update_app import pump_until

from rdp_kit_client import updates


def prefix_of(index):  # noqa: F811
    return index.folder / "tools" / updates.NAME


def test_a_window_of_the_old_version_keeps_the_way_back(index):  # noqa: F811
    index.publish(HAVE)
    index.install(HAVE)
    index.publish(NEW)
    assert index.run("update").returncode == 0
    updates.settled(prefix_of(index), HAVE)  # one that was still starting
    assert updates.waits(prefix_of(index))
    updates.settled(prefix_of(index), NEW)
    assert not updates.waits(prefix_of(index))


def test_ctrl_c_while_it_is_replaced(index):  # noqa: F811
    """In a terminal the key reaches uv too."""
    index.publish(HAVE)
    index.install(HAVE)
    index.publish(NEW)
    slow, there = index.folder / "slow-uv", index.folder / "there"
    package = next(prefix_of(index).glob("lib/python*/site-packages")) / updates.MODULE
    slow.write_text(f"#!/bin/sh\ncase \"$1 $2\" in 'tool install') rm -r '{package}'; : > '{there}'; sleep 1;; esac\n"
                    f"exec '{index.env['UV']}' \"$@\"\n", encoding="utf-8")
    slow.chmod(0o755)
    process = subprocess.Popen([str(index.folder / "bin" / updates.NAME), "update"], start_new_session=True,
                               env=index.env | {"UV": str(slow)}, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                               encoding="utf-8")
    pump_until(there.exists, 60)
    os.killpg(process.pid, signal.SIGINT)
    os.killpg(process.pid, signal.SIGHUP)  # and the terminal is closed
    said = process.communicate(timeout=60)[0]
    assert index.version() == NEW and process.returncode == 0, said
def test_whatever_ends_the_replacing_the_old_one_is_put_back(index, monkeypatch, tmp_path):  # noqa: F811
    index.publish(HAVE)
    index.install(HAVE)
    prefix = prefix_of(index)

    def ends(*args, env=None):
        shutil.rmtree(prefix)
        raise KeyboardInterrupt

    monkeypatch.setattr(updates, "run_uv", ends)
    with pytest.raises(KeyboardInterrupt):
        updates.put(updates.Newer(NEW), tmp_path, prefix, HAVE)
    assert index.version() == HAVE and not updates.waits(prefix)


def test_pypi_is_ahead_of_github(index):  # noqa: F811
    index.publish(HAVE)
    index.install(HAVE)
    index.publish(NEW)
    index.publish("20261229.11")
    index.releases.pop(0)
    done = index.run("update")
    assert done.returncode == 0 and index.version() == NEW, done.stdout
