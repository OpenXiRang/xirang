"""Native formal verification engine for OpenXiRang TickIR."""
from .equiv import check_equiv_z3, run_yosys_equiv
from .lean4 import LeanBundle, emit_lean4_bundle, emit_lean4_module
from .lift import find_yosys, lift_rtlil_json, lift_verilog_to_tickir
from .smt import (
    check_non_vacuity,
    check_properties_kinduct,
    check_properties_z3,
    find_bitwuzla,
    run_mutation_kill,
)
from .theorems import (
    verify_abi_formal,
    verify_all_compiler_theorems,
    verify_cdc_formal,
    verify_pwr_formal,
    verify_reg_formal,
    verify_sched_formal,
)

__all__ = [
    "LeanBundle",
    "check_equiv_z3",
    "check_non_vacuity",
    "check_properties_kinduct",
    "check_properties_z3",
    "emit_lean4_bundle",
    "emit_lean4_module",
    "find_bitwuzla",
    "find_yosys",
    "lift_rtlil_json",
    "lift_verilog_to_tickir",
    "run_mutation_kill",
    "run_yosys_equiv",
    "verify_abi_formal",
    "verify_all_compiler_theorems",
    "verify_cdc_formal",
    "verify_pwr_formal",
    "verify_reg_formal",
    "verify_sched_formal",
]
