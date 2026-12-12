"""Explore your Letterboxd library."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("projectsummer")
except PackageNotFoundError:
    __version__ = "0+unknown"
