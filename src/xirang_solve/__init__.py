"""Compatibility shim forwarding xirang_solve to xirang.solve."""
import sys as _sys
import xirang.solve as _impl

_sys.modules[__name__] = _impl
