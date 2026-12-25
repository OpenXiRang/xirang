"""ShouMu (寿木) multi-backend SoC SDK compatibility shim (delegates to standalone `shoumu` when installed)."""
try:
    import shoumu as _standalone_shoumu
    from shoumu import (
        DEFAULT_RUST_BACKEND,
        REGISTRY,
        Backend,
        BackendRegistry,
        DeviceModel,
        EmbassyRsBackend,
        FieldModel,
        FunctionBackend,
        IrqModel,
        LinuxDrvBackend,
        MemRegionModel,
        RegModel,
        ShouMuBackend,
        SocModel,
        ZephyrDrvBackend,
        backend,
        emit_qemu_dev,
        emit_renode_cs,
        emit_verilator_dpi,
        from_cmsis_svd,
        from_json,
        from_regmap_yaml,
        from_xirang_ctx,
        get_backend,
        list_backends,
        register_backend,
        render_bundle,
        render_datasheet,
        render_ld,
        render_tests,
    )
except ModuleNotFoundError:
    _standalone_shoumu = None
    from . import backends as _backends  # noqa: F401
    from .async_hal import EmbassyRsBackend, LinuxDrvBackend, ShouMuBackend, ZephyrDrvBackend
    from .bundle import render_bundle, render_datasheet, render_ld
    from .deser import from_cmsis_svd, from_json, from_regmap_yaml, from_xirang_ctx
    from .ir import DeviceModel, FieldModel, IrqModel, MemRegionModel, RegModel, SocModel
    from .registry import (
        DEFAULT_RUST_BACKEND,
        REGISTRY,
        Backend,
        BackendRegistry,
        FunctionBackend,
        backend,
        get_backend,
        list_backends,
        register_backend,
    )
    from .sim_stub import emit_qemu_dev, emit_renode_cs, emit_verilator_dpi
    from .tests_gen import render_tests

__all__ = [
    "Backend",
    "BackendRegistry",
    "DEFAULT_RUST_BACKEND",
    "DeviceModel",
    "EmbassyRsBackend",
    "FieldModel",
    "FunctionBackend",
    "IrqModel",
    "LinuxDrvBackend",
    "MemRegionModel",
    "REGISTRY",
    "RegModel",
    "ShouMuBackend",
    "SocModel",
    "ZephyrDrvBackend",
    "backend",
    "emit_qemu_dev",
    "emit_renode_cs",
    "emit_verilator_dpi",
    "from_cmsis_svd",
    "from_json",
    "from_regmap_yaml",
    "from_xirang_ctx",
    "get_backend",
    "list_backends",
    "register_backend",
    "render_bundle",
    "render_datasheet",
    "render_ld",
    "render_tests",
]
