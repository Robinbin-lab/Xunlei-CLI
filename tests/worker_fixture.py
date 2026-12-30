"""Publish the real CLI readiness record for an in-process fake server."""
from functools import partial
from types import SimpleNamespace

from thunderctl import cli, service


def publish_endpoint(state, port, *, dispatch=False):
    fd = cli._acquire_instance_lock(state)
    try:
        service.publish(fd, state, port, SimpleNamespace(
            managed=False, enable_dispatch=dispatch, enable_links=False))
        return partial(cli._release_instance_lock, fd)
    except BaseException:
        cli._release_instance_lock(fd)
        raise
