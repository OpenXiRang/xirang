"""Compatibility shim forwarding xirang_gen to xirang.gen."""
import sys as _sys
import xirang.gen as _impl

_sys.modules[__name__] = _impl
