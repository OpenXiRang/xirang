"""逐脚能力画像展开：将声明式 pinProfile 列表展开为编译期掩码与模式清单。"""
from .manifest import Bad

VALID_MODES = {"out", "in", "bidir", "adc", "dac", "irq", "od", "deb"}


def _parse_mode(raw: str) -> tuple[set[str], str]:
    tokens = [t.strip().lower() for t in str(raw).replace("+", "-").replace(",", "-").split("-") if t.strip()]
    if not tokens:
        raise Bad(f"XR-PIN-002 空的引脚模式 {raw!r}")
    bad = [t for t in tokens if t not in VALID_MODES]
    if bad:
        raise Bad(f"XR-PIN-002 不认识的引脚模式词 {bad}（可选 {sorted(VALID_MODES)}）")
    tset = set(tokens)
    if "bidir" in tset:
        tset.update({"out", "in"})
    # 纯 adc 隐含输入采样路径；纯 dac 隐含输出驱动路径
    if "adc" in tset and "out" not in tset:
        tset.add("in")
    if "dac" in tset and "in" not in tset:
        tset.add("out")
    return tset, "-".join(tokens)


def expand_pin_profile(profile: list[dict]) -> tuple[dict[str, int], list[str]]:
    """展开 `pinProfile` 列表为 `(knobs_dict, per_pin_modes)`。

    每条支持 `{count?, pin?, mode}`：
    - `pin` 显式指定脚号（0..31）；
    - `count`（默认 1）按顺序分配下一个空闲脚号。
    返回 `numPins`、`outMask`、`inMask`、`adcMask`、`dacMask`、`irqMask`、`odMask`、`debMask`。
    """
    if not isinstance(profile, list) or not profile:
        raise Bad("XR-PIN-002 pinProfile 必须是非空列表")

    assigned: dict[int, tuple[set[str], str]] = {}
    auto_queue: list[tuple[set[str], str]] = []

    for idx, entry in enumerate(profile):
        if not isinstance(entry, dict) or "mode" not in entry:
            raise Bad(f"XR-PIN-002 pinProfile[{idx}] 必须包含 mode")
        tset, label = _parse_mode(entry["mode"])
        if "pin" in entry and entry["pin"] is not None:
            p = entry["pin"]
            if not isinstance(p, int) or isinstance(p, bool) or not (0 <= p < 32):
                raise Bad(f"XR-PIN-002 pinProfile[{idx}].pin={p!r} 超出 0..31")
            if p in assigned:
                raise Bad(f"XR-PIN-002 pinProfile 引脚 {p} 被重复分配")
            assigned[p] = (tset, label)
        else:
            cnt = entry.get("count", 1)
            if not isinstance(cnt, int) or isinstance(cnt, bool) or cnt < 1:
                raise Bad(f"XR-PIN-002 pinProfile[{idx}].count={cnt!r} 必须是正整数")
            for _ in range(cnt):
                auto_queue.append((tset, label))

    cursor = 0
    for item in auto_queue:
        while cursor in assigned:
            cursor += 1
        if cursor >= 32:
            raise Bad("XR-PIN-002 pinProfile 总引脚数超过 32")
        assigned[cursor] = item
        cursor += 1

    num_pins = max(assigned) + 1
    out_m = in_m = adc_m = dac_m = irq_m = od_m = deb_m = 0
    modes: list[str] = []
    for p in range(num_pins):
        tset, label = assigned.get(p, (set(), "unused"))
        modes.append(label)
        bit = 1 << p
        if "out" in tset:
            out_m |= bit
        if "in" in tset:
            in_m |= bit
        if "adc" in tset:
            adc_m |= bit
        if "dac" in tset:
            dac_m |= bit
        if "irq" in tset:
            irq_m |= bit
        if "od" in tset:
            od_m |= bit
        if "deb" in tset:
            deb_m |= bit

    return {
        "numPins": num_pins,
        "outMask": out_m,
        "inMask": in_m,
        "adcMask": adc_m,
        "dacMask": dac_m,
        "irqMask": irq_m,
        "odMask": od_m,
        "debMask": deb_m,
    }, modes
