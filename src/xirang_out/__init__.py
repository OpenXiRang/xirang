"""Compatibility shim forwarding xirang_out to xirang.out."""
import sys as _sys
import xirang.out as _impl

_sys.modules[__name__] = _impl
