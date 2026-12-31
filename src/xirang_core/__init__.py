"""Compatibility shim forwarding xirang_core to xirang.core."""
import sys as _sys
import xirang.core as _impl

_sys.modules[__name__] = _impl
