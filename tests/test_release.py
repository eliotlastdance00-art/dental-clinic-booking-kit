"""A version is one number in one commit: the program, the image in compose.yaml and the tag (#98)."""
import os
import re

from bot import __version__
from bot.config import ROOT


def read(name):
    return (ROOT / name).read_text(encoding="utf-8")


def test_compose_starts_the_image_of_this_version():
    """update.sh goes to the tag of a version; compose.yaml there has to name the image of the same version."""
    images = re.findall(r"image: \$\{KIT_IMAGE:-(\S+?)\}:(\S+)", read("compose.yaml"))
    assert images == [("ghcr.io/eliotlastdance00-art/dental-clinic-booking-kit", __version__)]


def test_the_release_publishes_under_the_name_that_compose_asks_for():
    assert "IMAGE: ghcr.io/eliotlastdance00-art/dental-clinic-booking-kit\n" in read(".github/workflows/release.yml")


def test_the_update_command_can_be_started():
    assert os.access(ROOT / "update.sh", os.X_OK)
    assert "./update.sh" in read("README.md")
