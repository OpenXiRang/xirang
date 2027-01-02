"""xirang.gen 初始化：向统一注册表注入多语言后端驱动。"""
from xirang.back.polyglot_drivers import POLYGLOT_DRIVERS
from xirang.core.ext import REGISTRY, DriverSpec

for _drv in POLYGLOT_DRIVERS:
    REGISTRY.register_driver(
        DriverSpec(
            name=_drv.name,
            desc=f"{_drv.name} integrated polyglot driver",
            maturity=_drv.maturity,
            build_fn=_drv.elaborate,
        ),
        override=True,
    )
