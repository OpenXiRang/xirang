"""Native formal verification engine for OpenXiRang AssemblyIR x TickIR."""
from .contracts import (
    verify_pkg_abi_formal,
    verify_pkg_cdc_formal,
    verify_pkg_pwr_formal,
    verify_pkg_reg_formal,
    verify_pkg_sched_formal,
    verify_workspace_formal,
)
from .equiv import (
    check_equiv_z3,
    emit_verilog_from_tickir,
    run_yosys_equiv,
    verify_tickir_roundtrip_equiv,
)
from .lean4 import (
    LeanBundle,
    emit_coh_dir_lean,
    emit_lean4_bundle,
    emit_lean4_module,
    emit_multiarch_spec_lean,
    emit_ooo_rob_lean,
    emit_soc_compose_lean,
)
from .lift import find_yosys, lift_rtlil_json, lift_verilog_to_tickir
from .smt import (
    benchmark_solver_scaling,
    check_async_interleaving_z3,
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
    "benchmark_solver_scaling",
    "emit_coh_dir_lean",
    "emit_multiarch_spec_lean",
    "emit_ooo_rob_lean",
    "emit_soc_compose_lean",
    "check_async_interleaving_z3",
    "check_equiv_z3",
    "check_non_vacuity",
    "check_properties_kinduct",
    "check_properties_z3",
    "emit_lean4_bundle",
    "emit_lean4_module",
    "emit_verilog_from_tickir",
    "find_bitwuzla",
    "find_yosys",
    "lift_rtlil_json",
    "lift_verilog_to_tickir",
    "run_mutation_kill",
    "run_yosys_equiv",
    "verify_abi_formal",
    "verify_all_compiler_theorems",
    "verify_cdc_formal",
    "verify_pkg_abi_formal",
    "verify_pkg_cdc_formal",
    "verify_pkg_pwr_formal",
    "verify_pkg_reg_formal",
    "verify_pkg_sched_formal",
    "verify_pwr_formal",
    "verify_reg_formal",
    "verify_sched_formal",
    "verify_tickir_roundtrip_equiv",
    "verify_workspace_formal",
]
