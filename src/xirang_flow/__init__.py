"""Compatibility shim forwarding xirang_flow to xirang.flow."""
import sys as _sys
import xirang.flow as _impl

_sys.modules[__name__] = _impl
