"""Sable Claim Engine — package root."""

import urllib3

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

__version__ = "2.0.0"
__all__ = ["__version__"]
