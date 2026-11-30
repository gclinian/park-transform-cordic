# pt_power.tcl -- post-route power of one placed-and-routed park_core with
# PrimePower (pt_shell, power_enable_analysis), averaged mode:
#
#   netlist      IC Compiler's routed netlist (park_core_pnr.v)
#   parasitics   IC Compiler's Cmax extraction (park_core_pnr.spef.max)
#   library      NLDM slow corner ss0p95v125c, the corner of setup sign-off and
#                of the synthesis track's power estimates
#   clock        the run's constraints.sdc, propagated through the routed tree
#   activity     SAIF of the SDF-annotated gate-level simulation of the same
#                routed netlist (slow-corner delays) over a window of a
#                continuous request stream (pnr/power_pnr.py)
#
# Variables, set before this script runs (pt_shell -x "set NAME value; ..."):
#   NETLIST, SPEF, SDC   as above
#   SAIF                 switching activity of the window
#   SAIF_SCOPE           instance of the routed netlist in the SAIF (strip path)
#   OUT_DIR              directory for reports and the run record
# Environment: SAED32_ROOT.

set run_start [clock seconds]
foreach required {NETLIST SPEF SDC SAIF SAIF_SCOPE OUT_DIR} {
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

set LIB_NAME  saed32rvt_ss0p95v125c     ;# slow corner, as in setup sign-off and synthesis
set lib_db_dir [file join $::env(SAED32_ROOT) lib stdcell_rvt db_nldm]
set rpt_dir [file join $OUT_DIR reports]
file mkdir $rpt_dir

# PrimePower: power analysis in pt_shell (license feature PrimePower)
set_app_var power_enable_analysis true
set_app_var power_analysis_mode averaged
set_app_var search_path [concat [list . $lib_db_dir] $search_path]
set_app_var link_path [list * ${LIB_NAME}.db]

must read_verilog $NETLIST
current_design park_core
must link_design park_core
must read_parasitics -format SPEF $SPEF
must read_sdc $SDC
set_propagated_clock [all_clocks]
update_timing -full

must read_saif -strip_path $SAIF_SCOPE $SAIF
redirect [file join $rpt_dir activity.rpt] { report_switching_activity }
redirect [file join $rpt_dir check_power.rpt] { check_power }
must update_power
# five significant digits: the default prints values of 10 mW and more with three only
redirect [file join $rpt_dir power.rpt] { report_power -nosplit -significant_digits 5 }
redirect [file join $rpt_dir power_hier.rpt] { report_power -hierarchy -levels 1 -nosplit -significant_digits 5 }

redirect [file join $rpt_dir units.rpt] { report_units }
redirect [file join $rpt_dir licenses.rpt] { list_licenses }
set fh [open [file join $OUT_DIR run_info.txt] w]
puts $fh "pt_version=$sh_product_version"
puts $fh "library=$LIB_NAME"
puts $fh "power_analysis_mode=[get_app_var power_analysis_mode]"
puts $fh "clock_period_ns=[get_attribute [get_clocks clk] period]"
puts $fh "pt_seconds=[expr {[clock seconds] - $run_start}]"
puts $fh "status=done"
close $fh
exit 0
