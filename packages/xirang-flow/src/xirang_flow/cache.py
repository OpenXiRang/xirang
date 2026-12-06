"""内容寻址构建缓存与 16 GB 内存/负载感知并发调度。"""
import hashlib
import json
import os
import pathlib


def mem_aware_workers(requested_j: int = 1, max_load: float | None = None,
                      mb_per_worker: int = 1500) -> int:
    """结合可用物理内存（/proc/meminfo MemAvailable）与系统负载动态收敛并发数。"""
    j = max(1, int(requested_j or 1))
    try:
        for line in pathlib.Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemAvailable:"):
                kb = int(line.split()[1])
                cap = max(1, (kb // 1024) // mb_per_worker)
                j = min(j, cap)
                break
    except Exception:
        pass
    if max_load is not None:
        try:
            load1 = os.getloadavg()[0]
            if load1 >= float(max_load):
                j = 1
        except Exception:
            pass
    return max(1, j)


def cache_key(digest: str, knobs: dict, view: str = "sim", tool_digest: str = "") -> str:
    h = hashlib.sha256()
    h.update(digest.encode())
    h.update(json.dumps(knobs, sort_keys=True, ensure_ascii=False).encode())
    h.update(view.encode())
    h.update(tool_digest.encode())
    return h.hexdigest()[:24]


def cache_get(root: pathlib.Path, key: str) -> dict | None:
    f = root / ".xirang" / "cache" / f"{key}.json"
    if not f.is_file():
        return None
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except Exception:
        return None


def cache_put(root: pathlib.Path, key: str, payload: dict) -> pathlib.Path:
    d = root / ".xirang" / "cache"
    d.mkdir(parents=True, exist_ok=True)
    f = d / f"{key}.json"
    f.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return f
