"""Compatibility shim forwarding xirang_back to xirang.back."""
import sys as _sys
import xirang.back as _impl

_sys.modules[__name__] = _impl
