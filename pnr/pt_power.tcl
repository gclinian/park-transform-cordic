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

# Nets driven by the block's input ports.  PrimePower charges a net's
# switching power to the cell that drives it, and these nets have none inside
# the block: the clock port is an ideal source (the SDC gives only the data
# inputs a driving cell, which is outside the block too).  Their switching
# power is therefore in no group of power.rpt.  Recorded here: each such net's
# extracted capacitance, toggle rate (from the SAIF) and PrimePower's switching
# power for it, and PrimePower's own factor between switching power and
# 0.5 x C x toggle rate on the cell-driven top-level nets (V^2 of the rail), so
# parse_pnr.py can state what the excluded nets would add, as an estimate.
set clk_net [get_nets -of_objects [get_ports clk]]
set port_nets {}
redirect [file join $rpt_dir port_nets.rpt] {
    puts "# net cap_max_ff toggle_rate_per_ns primepower_switching_w (nets driven by an input port)"
    foreach_in_collection port [all_inputs] {
        set net [get_nets -quiet -of_objects $port]
        if {[sizeof_collection $net] == 0} { continue }
        set name [get_object_name $net]
        puts [format "%s %.6f %.9g %.9g" $name [get_attribute $net total_capacitance_max] \
            [get_attribute $net toggle_rate] [get_attribute $net switching_power]]
        lappend port_nets $name
    }
}
set v2_sum_sw 0.0
set v2_sum_ctr 0.0
set v2_min ""
set v2_max ""
foreach_in_collection net [get_nets *] {
    if {[lsearch -exact $port_nets [get_object_name $net]] >= 0} { continue }
    set sw [get_attribute -quiet $net switching_power]
    set cap [get_attribute -quiet $net total_capacitance_max]
    set tr [get_attribute -quiet $net toggle_rate]
    if {$sw eq "" || $cap eq "" || $tr eq "" || $sw <= 0 || $cap <= 0 || $tr <= 0} { continue }
    set ctr [expr {0.5 * $cap * 1e-15 * $tr * 1e9}]
    set v2 [expr {$sw / $ctr}]
    set v2_sum_sw [expr {$v2_sum_sw + $sw}]
    set v2_sum_ctr [expr {$v2_sum_ctr + $ctr}]
    if {$v2_min eq "" || $v2 < $v2_min} { set v2_min $v2 }
    if {$v2_max eq "" || $v2 > $v2_max} { set v2_max $v2 }
}
if {$v2_sum_ctr <= 0} {
    puts "PARK-ERROR: no cell-driven top-level net with switching power"
    exit 4
}
redirect [file join $rpt_dir units.rpt] { report_units }
redirect [file join $rpt_dir licenses.rpt] { list_licenses }
set fh [open [file join $OUT_DIR run_info.txt] w]
puts $fh "pt_version=$sh_product_version"
puts $fh "library=$LIB_NAME"
puts $fh "power_analysis_mode=[get_app_var power_analysis_mode]"
puts $fh "clock_period_ns=[get_attribute [get_clocks clk] period]"
puts $fh "clock_root_net=[get_object_name $clk_net]"
puts $fh "clock_port_driving_cell=[get_attribute -quiet [get_ports clk] driving_cell_rise]"
puts $fh "switching_v2_factor=[expr {$v2_sum_sw / $v2_sum_ctr}]"
puts $fh "switching_v2_factor_min=$v2_min"
puts $fh "switching_v2_factor_max=$v2_max"
puts $fh "pt_seconds=[expr {[clock seconds] - $run_start}]"
puts $fh "status=done"
close $fh
exit 0
