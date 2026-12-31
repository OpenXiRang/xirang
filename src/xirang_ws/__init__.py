"""Compatibility shim forwarding xirang_ws to xirang.ws."""
import sys as _sys
import xirang.ws as _impl

_sys.modules[__name__] = _impl
