"""Compatibility shim forwarding xirang_area to xirang.area."""
import sys as _sys
import xirang.area as _impl

_sys.modules[__name__] = _impl
