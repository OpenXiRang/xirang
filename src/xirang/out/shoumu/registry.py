"""Open backend registry for ShouMu SDK supporting built-in and Custom third-party backends."""
from __future__ import annotations

import dataclasses
from typing import Protocol, runtime_checkable

from .ir import SocModel

DEFAULT_RUST_BACKEND = "tock-registers"


@runtime_checkable
class Backend(Protocol):
    """Contract implemented by all ShouMu built-in and Custom backends."""

    name: str
    language: str
    ext: str
    desc: str

    def render(self, soc: SocModel) -> str:
        ...


@dataclasses.dataclass(frozen=True)
class FunctionBackend:
    """Adapter wrapping a pure render(soc) -> str callable as a Backend."""

    name: str
    language: str
    ext: str
    desc: str
    fn: object

    def render(self, soc: SocModel) -> str:
        return self.fn(soc)  # type: ignore[operator]


class BackendRegistry:
    """Extensible registry mapping backend names to Backend implementations."""

    def __init__(self) -> None:
        self._backends: dict[str, Backend] = {}

    def register(self, backend: Backend, *, override: bool = False) -> Backend:
        if not override and backend.name in self._backends:
            raise ValueError(f"ShouMu backend already registered: {backend.name!r}")
        self._backends[backend.name] = backend
        return backend

    def resolve_name(self, name: str) -> str:
        return DEFAULT_RUST_BACKEND if name == "rust" else name

    def get(self, name: str) -> Backend:
        key = self.resolve_name(name)
        b = self._backends.get(key)
        if b is None:
            avail = ", ".join(sorted(self._backends))
            raise KeyError(f"Unknown ShouMu backend {name!r}; available: {avail}")
        return b

    def list_backends(self) -> tuple[Backend, ...]:
        return tuple(self._backends[k] for k in sorted(self._backends))


REGISTRY = BackendRegistry()


def register_backend(backend: Backend, *, override: bool = False) -> Backend:
    """Register a built-in or Custom ShouMu backend."""
    return REGISTRY.register(backend, override=override)


def get_backend(name: str) -> Backend:
    """Look up a ShouMu backend (alias `rust` -> `tock-registers`)."""
    return REGISTRY.get(name)


def list_backends() -> tuple[Backend, ...]:
    """Return all registered ShouMu backends in sorted order."""
    return REGISTRY.list_backends()


def backend(name: str, *, language: str, ext: str, desc: str):
    """Decorator registering a render(soc) -> str function into REGISTRY."""
    def deco(fn):
        register_backend(
            FunctionBackend(name=name, language=language, ext=ext, desc=desc, fn=fn),
            override=True,
        )
        return fn
    return deco
