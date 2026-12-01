# pt_signoff.tcl -- post-route static timing of one placed-and-routed park_core
# with Synopsys PrimeTime, on two corners, from the routed netlist and the
# parasitics IC Compiler extracted from TLU+ (SPEF), with the run's
# constraints.sdc (Design Compiler's SDC with the clock period and the I/O
# delays rescaled to the run's period by pnr/run_pnr.py) and a propagated clock:
#
#   slow corner  NLDM ss0p95v125c, Cmax SPEF: setup, hold, design rules (max
#                capacitance, max transition, with the library limits)
#   fast corner  NLDM ff1p16vn40c, Cmin SPEF: hold
#
# The slow corner also reports the worst setup path of each path group
# (reg2reg, in2reg, reg2out: timing_groups.rpt).
# It also records the clock root net (from the clk port, which the SDC leaves
# without a driving cell, i.e. an ideal source, to the first clock-tree
# buffers or flip-flops): capacitance, loads, flip-flops among them.
#
# After the slow-corner reports, the worst setup path is timed a second time
# with every wire's resistance and capacitance removed (interconnect.rpt), to
# measure what the interconnect costs on that path; this is for reading only.
#
# Variables, set before this script runs (pt_shell -x "set NAME value; ..."):
#   NETLIST   post-route Verilog netlist (park_core_pnr.v)
#   SPEF_MAX  post-route parasitics, Cmax extraction (park_core_pnr.spef.max)
#   SPEF_MIN  post-route parasitics, Cmin extraction (park_core_pnr.spef.min)
#   SDC       the run's constraints.sdc
#   OUT_DIR   directory for reports and the run record
# Environment: SAED32_ROOT.
#
# No on-chip variation, no crosstalk, no hold uncertainty (none in the SDC).

set run_start [clock seconds]
foreach required {NETLIST SPEF_MAX SPEF_MIN SDC OUT_DIR} {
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

set LIB_NAME  saed32rvt_ss0p95v125c     ;# slow corner, as in synthesis and IC Compiler
set FAST_LIB  saed32rvt_ff1p16vn40c     ;# fast corner, the min library of IC Compiler
set lib_db_dir [file join $::env(SAED32_ROOT) lib stdcell_rvt db_nldm]
set rpt_dir [file join $OUT_DIR reports]
file mkdir $rpt_dir
set_app_var search_path [concat [list . $lib_db_dir] $search_path]

proc load_corner {lib spef sdc} {
    global NETLIST
    set_app_var link_path [list * ${lib}.db]
    must read_verilog $NETLIST
    current_design park_core
    must link_design park_core
    must read_parasitics -format SPEF $spef
    must read_sdc $sdc
    set_propagated_clock [all_clocks]
    update_timing -full
}

# ===========================================================================
# Slow corner: setup, hold, design rules
# ===========================================================================
load_corner $LIB_NAME $SPEF_MAX $SDC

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
# Every violation: setup, hold and the design rules (max capacitance, max
# transition) with the library limits; parse_pnr.py counts each section.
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

# Worst setup path per path group, for reading only: register to register,
# input port to register, register to output port.  The rotator cores (ARCH 3,
# 4) scale their inputs by a constant between the input pins and their first
# register, so their clock is compared with the other cores only with this
# split (docs/DESIGN.md 9.2).
set reg_clock_pins [all_registers -clock_pins]
set reg_data_pins  [all_registers -data_pins]
set data_inputs    [remove_from_collection [all_inputs] [get_ports clk]]
set data_outputs   [all_outputs]
redirect [file join $rpt_dir timing_groups.rpt] {
    puts "GROUP reg2reg: worst setup path from a register to a register"
    report_timing -from $reg_clock_pins -to $reg_data_pins -delay_type max -max_paths 1 \
        -input_pins -nets -significant_digits 3 -nosplit
    puts "GROUP in2reg: worst setup path from a data input port to a register"
    report_timing -from $data_inputs -to $reg_data_pins -delay_type max -max_paths 1 \
        -input_pins -nets -significant_digits 3 -nosplit
    puts "GROUP reg2out: worst setup path from a register to an output port"
    report_timing -from $reg_clock_pins -to $data_outputs -delay_type max -max_paths 1 \
        -input_pins -nets -significant_digits 3 -nosplit
}

# The clock root: the net from the clk port to the first clock-tree buffers
# (or straight to the flip-flops).  The SDC gives the data inputs a driving
# cell but not clk, so the clock enters from an ideal source.
set clk_net [get_nets -of_objects [get_ports clk]]
set clk_loads [get_pins -leaf -of_objects $clk_net -filter "direction==in"]
set clk_load_cells [get_cells -of_objects $clk_loads]
set clock_root_cap [get_attribute $clk_net total_capacitance_max]
set clock_root_wire_cap [get_attribute $clk_net wire_capacitance_max]
set clock_root_loads [sizeof_collection $clk_loads]
set clock_root_seq [sizeof_collection [filter_collection $clk_load_cells "is_sequential==true"]]
set clock_port_driver [get_attribute -quiet [get_ports clk] driving_cell_rise]

set wns_max [get_attribute [get_timing_paths -delay_type max] slack]
set wns_min [get_attribute [get_timing_paths -delay_type min] slack]

# ---------------------------------------------------------------------------
# Interconnect on the worst setup path.  Capacitance of each net the path
# drives (wire and pin share), then the same path (same startpoint, every pin,
# same endpoint) timed again with every wire's resistance and capacitance set
# to zero: the data-path delay difference is what the wires cost, as RC delay
# and as load on the driving cells.  The clock nets lose their wires too; the
# data-path delay excludes the launch clock latency.
# ---------------------------------------------------------------------------
set p [get_timing_paths -delay_type max]
set sp [get_object_name [get_attribute $p startpoint]]
set ep [get_object_name [get_attribute $p endpoint]]
set data_rc [expr {[get_attribute $p arrival] - [get_attribute $p startpoint_clock_latency]}]
set wire_cap 0.0
set pin_cap 0.0
set nets 0
set through {}
set points [get_attribute $p points]
set last [expr {[sizeof_collection $points] - 1}]
set k 0
foreach_in_collection pt $points {
    set obj [get_attribute $pt object]
    set name [get_object_name $obj]
    if {$k > 0 && $k < $last} { lappend through $name }
    set drives [expr {[get_attribute $obj object_class] eq "port"
                      ? [get_attribute $obj direction] eq "in"
                      : [get_attribute $obj direction] eq "out"}]
    if {$drives && $k < $last} {
        set net [get_nets -of_objects $obj]
        set wire_cap [expr {$wire_cap + [get_attribute $net wire_capacitance_max]}]
        set pin_cap  [expr {$pin_cap + [get_attribute $net pin_capacitance_max]}]
        incr nets
    }
    incr k
}
redirect [file join $rpt_dir interconnect.rpt] {
    puts "Worst setup path with the extracted parasitics (slow corner)"
    report_timing -from $sp -to $ep -delay_type max -input_pins -nets -capacitance \
        -significant_digits 4 -nosplit
}
remove_annotated_parasitics
remove_wire_load_model
set_load 0 [get_nets -hierarchical *]
set_resistance 0 [get_nets -hierarchical *]
update_timing -full
set through_opts {}
foreach name $through { lappend through_opts -through $name }
set q [eval [concat [list get_timing_paths -delay_type max -from $sp -to $ep] $through_opts]]
if {[sizeof_collection $q] != 1} {
    puts "PARK-ERROR: the worst setup path was not found again without wires"
    exit 4
}
set data_nowire [expr {[get_attribute $q arrival] - [get_attribute $q startpoint_clock_latency]}]
set slack_nowire [get_attribute $q slack]
redirect -append [file join $rpt_dir interconnect.rpt] {
    puts ""
    puts "The same path (every pin) with zero wire resistance and capacitance on every net"
    eval [concat [list report_timing -delay_type max -input_pins -nets -capacitance \
        -significant_digits 4 -nosplit -from $sp -to $ep] $through_opts]
    puts ""
    puts "SUMMARY nets_driven=$nets wire_cap_ff=$wire_cap pin_cap_ff=$pin_cap"
    puts "SUMMARY data_path_ns=$data_rc data_path_nowire_ns=$data_nowire slack_nowire_ns=$slack_nowire"
}

# ===========================================================================
# Fast corner: hold.  The run's SDC with the slow library and operating
# condition renamed to the fast ones (driving cells, wire-load model and
# operating condition are the only library references in it).
# ===========================================================================
remove_design -all
set fh [open $SDC r]
set sdc_text [read $fh]
close $fh
set slow_oc [regsub {^saed32rvt_} $LIB_NAME {}]
set fast_oc [regsub {^saed32rvt_} $FAST_LIB {}]
set n_lib [regsub -all $LIB_NAME $sdc_text $FAST_LIB sdc_text]
set n_oc [regsub -all "\\m${slow_oc}\\M" $sdc_text $fast_oc sdc_text]
if {$n_lib == 0 || $n_oc != 1} {
    puts "PARK-ERROR: fast-corner SDC: $n_lib library and $n_oc operating-condition references replaced"
    exit 5
}
set fast_sdc [file join $OUT_DIR constraints_fast.sdc]
set fh [open $fast_sdc w]
puts $fh "# Written by pnr/pt_signoff.tcl: the run's constraints.sdc with $LIB_NAME -> $FAST_LIB ($n_lib x)"
puts $fh "# and operating condition $slow_oc -> $fast_oc ($n_oc x); nothing else changed."
puts -nonewline $fh $sdc_text
close $fh
load_corner $FAST_LIB $SPEF_MIN $fast_sdc

redirect [file join $rpt_dir annotation_fast.rpt] { report_annotated_parasitics -check }
redirect [file join $rpt_dir global_timing_fast.rpt] { report_global_timing -delay_type min -significant_digits 3 }
redirect [file join $rpt_dir timing_min_fast.rpt] {
    report_timing -delay_type min -max_paths 1 -slack_lesser_than 100 -input_pins -nets \
        -transition_time -capacitance -path_type full_clock_expanded \
        -significant_digits 3 -nosplit
}
set wns_min_fast [get_attribute [get_timing_paths -delay_type min] slack]

set fh [open [file join $OUT_DIR run_info.txt] w]
puts $fh "pt_version=$sh_product_version"
puts $fh "library=$LIB_NAME"
puts $fh "fast_library=$FAST_LIB"
puts $fh "setup_wns_ns=$wns_max"
puts $fh "hold_wns_ns=$wns_min"
puts $fh "hold_fast_wns_ns=$wns_min_fast"
puts $fh "clock_root_net_cap_ff=$clock_root_cap"
puts $fh "clock_root_net_wire_cap_ff=$clock_root_wire_cap"
puts $fh "clock_root_net_loads=$clock_root_loads"
puts $fh "clock_root_net_flip_flops=$clock_root_seq"
puts $fh "clock_port_driving_cell=$clock_port_driver"
puts $fh "crit_nets_driven=$nets"
puts $fh "crit_wire_cap_ff=$wire_cap"
puts $fh "crit_pin_cap_ff=$pin_cap"
puts $fh "crit_data_path_ns=$data_rc"
puts $fh "crit_data_path_nowire_ns=$data_nowire"
puts $fh "crit_slack_nowire_ns=$slack_nowire"
puts $fh "pt_seconds=[expr {[clock seconds] - $run_start}]"
puts $fh "status=done"
close $fh
exit 0
