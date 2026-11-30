# pt_signoff.tcl -- post-route static timing of one placed-and-routed park_core
# with Synopsys PrimeTime: the routed netlist written by IC Compiler, the
# parasitics IC Compiler extracted from TLU+ (SPEF), the SDC that Design
# Compiler wrote for the same run, and a propagated clock.
#
# Variables, set before this script runs (pt_shell -x "set NAME value; ..."):
#   NETLIST   post-route Verilog netlist (park_core_pnr.v)
#   SPEF      post-route parasitics (park_core_pnr.spef)
#   SDC       the synthesis SDC of the same run (park_core.sdc)
#   OUT_DIR   directory for reports and the run record
# Environment: SAED32_ROOT.
#
# Stage of every number produced here: post-route, extracted parasitics
# (TLU+ Cmax, from IC Compiler), NLDM ss0p95v125c, propagated clock, single
# corner for setup and hold, no on-chip variation, no crosstalk.

set run_start [clock seconds]
foreach required {NETLIST SPEF SDC OUT_DIR} {
    if {![info exists $required]} {
        puts "PARK-ERROR: variable $required is not set"
        exit 2
    }
}
proc must {args} {
    if {[catch {uplevel 1 $args} result] || $result == 0} {
        puts "PARK-ERROR: '[lindex $args 0]' failed: $result"
        exit 3
    }
    return $result
}

set LIB_NAME saed32rvt_ss0p95v125c
set lib_db_dir [file join $::env(SAED32_ROOT) lib stdcell_rvt db_nldm]
set rpt_dir [file join $OUT_DIR reports]
file mkdir $rpt_dir

set_app_var search_path [concat [list . $lib_db_dir] $search_path]
set_app_var link_path   [list * ${LIB_NAME}.db]

must read_verilog $NETLIST
current_design park_core
must link_design park_core
must read_parasitics -format SPEF $SPEF
must read_sdc $SDC
set_propagated_clock [all_clocks]
update_timing -full

redirect [file join $rpt_dir annotation.rpt] { report_annotated_parasitics -check }
redirect [file join $rpt_dir check_timing.rpt] { check_timing -verbose }
redirect [file join $rpt_dir global_timing.rpt] { report_global_timing -significant_digits 3 }
redirect [file join $rpt_dir timing_max.rpt] {
    report_timing -delay_type max -max_paths 1 -slack_lesser_than 100 -input_pins -nets \
        -transition_time -capacitance -path_type full_clock_expanded \
        -significant_digits 3 -nosplit
}
redirect [file join $rpt_dir timing_min.rpt] {
    report_timing -delay_type min -max_paths 1 -slack_lesser_than 100 -input_pins -nets \
        -transition_time -capacitance -path_type full_clock_expanded \
        -significant_digits 3 -nosplit
}
redirect [file join $rpt_dir constraints.rpt] { report_constraint -all_violators -nosplit -significant_digits 3 }
redirect [file join $rpt_dir clock_skew.rpt] {
    report_clock_timing -type skew -setup -significant_digits 3 -nosplit
    report_clock_timing -type skew -hold -significant_digits 3 -nosplit
}
redirect [file join $rpt_dir clock_summary.rpt] {
    report_clock_timing -type summary -significant_digits 3 -nosplit
}

# Worst setup slack per block (endpoint inside the block), for reading only.
redirect [file join $rpt_dir timing_blocks.rpt] {
    set blocks {}
    foreach_in_collection c [get_cells * -filter "is_hierarchical==true"] {
        lappend blocks [get_object_name $c]
    }
    foreach block $blocks {
        set endpoints [filter_collection [all_registers -data_pins] "full_name =~ $block/*"]
        if {[sizeof_collection $endpoints] == 0} { continue }
        puts "BLOCK $block: worst setup path ending at a register inside the block"
        report_timing -to $endpoints -delay_type max -max_paths 1 -input_pins -nets \
            -significant_digits 3 -nosplit
    }
    puts "BLOCK outputs: worst setup path ending at an output port"
    report_timing -to [all_outputs] -delay_type max -max_paths 1 -significant_digits 3 -nosplit
}

set wns_max [get_attribute [get_timing_paths -delay_type max] slack]
set wns_min [get_attribute [get_timing_paths -delay_type min] slack]
set fh [open [file join $OUT_DIR run_info.txt] w]
puts $fh "pt_version=$sh_product_version"
puts $fh "library=$LIB_NAME"
puts $fh "setup_wns_ns=$wns_max"
puts $fh "hold_wns_ns=$wns_min"
puts $fh "pt_seconds=[expr {[clock seconds] - $run_start}]"
puts $fh "status=done"
close $fh
exit 0
