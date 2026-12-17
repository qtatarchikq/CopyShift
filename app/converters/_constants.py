"""Shared internal constants for the app.converters package.

Imported only by converter modules; not part of the public API.
"""

import re

# Control characters that are illegal in XML 1.0 and WordprocessingML text runs
XML_ILLEGAL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")
