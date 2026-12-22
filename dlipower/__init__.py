# Copyright (c) 2009-2015, Dwight Hubbard
# Copyrights licensed under the New BSD License
# See the accompanying LICENSE.txt file for terms.

import importlib.metadata
import json
import os
import tomllib
from pathlib import Path

from .dlipower import Outlet, PowerSwitch, DLIPowerException

__all__ = ["dlipower"]
try:
    __version__ = importlib.metadata.version("dlipower")
except importlib.metadata.PackageNotFoundError:
    # Source checkouts can be imported before installing the distribution.
    project_file = Path(__file__).resolve().parent.parent / "pyproject.toml"
    if project_file.is_file():
        with project_file.open("rb") as fh:
            __version__ = tomllib.load(fh)["project"]["version"]
    else:
        __version__ = "0.0.0"
__git_version__ = str("")
__git_origin__ = str("")
__git_branch__ = str("")
__git_hash__ = str("")
__source_url__ = str("")

# noinspection PyUnresolvedReferences
__metadata_filename__ = os.path.join(os.path.dirname(__file__), "package_metadata.json")
if os.path.exists(__metadata_filename__):  # pragma: no cover
    with open(__metadata_filename__, encoding="utf-8") as fh:
        _package_metadata = json.load(fh)
        __version__ = str(_package_metadata["version"])
        __git_version__ = str(_package_metadata["git_version"])
        __git_origin__ = str(_package_metadata["git_origin"])
        __git_branch__ = str(_package_metadata["git_branch"])
        __git_hash__ = str(_package_metadata["git_hash"])
        __git_base_url__ = "https://github.com/dwighthubbard/python-dlipower"
        if __git_origin__.endswith(".git"):  # pragma: no cover
            __git_base_url__ = __git_origin__[:-4].strip("/")
        __source_url__ = __git_base_url__ + "/tree/" + __git_hash__
