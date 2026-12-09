"""系统求解层：Diplomacy 双边协商、XR-SCHED-003 切点定理、XR-NOC-001 与能力绑定。"""
from .capability import check_capabilities
from .diplomacy import SolvedSnapshot, solve_system
from .noc import verify_vc_stratification
from .sched import CombEdge, PortSigma, SchedReport, analyze_comb_loops

__all__ = [
    "CombEdge",
    "PortSigma",
    "SchedReport",
    "SolvedSnapshot",
    "analyze_comb_loops",
    "check_capabilities",
    "solve_system",
    "verify_vc_stratification",
]
