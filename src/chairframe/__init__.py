"""ChairFrame-Server: streams pictures and videos to the photo frames in the house."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("chairframe-server")
except PackageNotFoundError:  # running from a source tree
    __version__ = "0.0.0"
