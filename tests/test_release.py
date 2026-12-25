"""A version is one number in one commit: the program, the image in compose.yaml and the tag (#98)."""
import os
import re

from bot import __version__
from bot.config import ROOT


def read(name):
    return (ROOT / name).read_text(encoding="utf-8")


def test_compose_starts_the_image_of_this_version():
    """update.sh goes to the tag of a version; compose.yaml there has to name the image of the same version."""
    compose = read("compose.yaml")
    images = re.findall(r"^x-kit-image: &kit-image \$\{KIT_IMAGE:-(\S+?)\}:(\S+)$", compose, re.M)
    assert images == [("ghcr.io/eliotlastdance00-art/dental-clinic-booking-kit", __version__)]
    used = re.findall(r"^    image: (.+)$", compose, re.M)
    assert used and set(used) - {"caddy:2"} == {"*kit-image"}         # the program and the agent: one number to change


def test_the_release_publishes_under_the_name_that_compose_asks_for():
    assert "IMAGE: ghcr.io/eliotlastdance00-art/dental-clinic-booking-kit\n" in read(".github/workflows/release.yml")


def test_the_update_command_can_be_started():
    assert os.access(ROOT / "update.sh", os.X_OK)
    assert "./update.sh" in read("README.md")


def test_a_check_in_a_workflow_can_stop_it():
    """`! grep ...` on a line of its own looks like a check, but the shell never stops there, whatever it finds."""
    lines = [f"{f.name}: {line.strip()}" for f in (ROOT / ".github/workflows").glob("*.yml") for line in f.read_text(encoding="utf-8").splitlines()]
    assert [x for x in lines if re.search(r": (- run: )?! ", x)] == []
