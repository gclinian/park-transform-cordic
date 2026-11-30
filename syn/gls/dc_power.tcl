# dc_power.tcl -- power of one synthesised park_core netlist with Design
# Compiler: DC's vectorless estimate (the same analysis as power.rpt of the
# synthesis run, as a check that this session reproduces the synthesis
# environment) and one analysis per SAIF file of gate-level switching activity.
#
# report_power leaves out the switching power of nets driven by input ports,
# and the clock net is one of them: the charging of the flip-flops' clock pins
# and of the clock wire.  Every analysis therefore also writes the power of
# each input-port net (report_power -net -include_input_nets), and
# clock_nets.rpt gives the capacitance of each clock net, split into the
# clock pins and the wire-load model's wire.
#
# Variables, set before this script runs (dc_shell -x "set NAME value; ..."):
#   NETLIST         gate-level netlist written by syn/dc_synth.tcl (park_core.v)
#   SDC             constraints written with it (park_core.sdc): clock, I/O
#                   delays, driving cells, loads, operating conditions and
#                   wire-load model of the synthesis run
#   LIB_NAME        target library of the synthesis run (run_info.txt "library")
#   SAIF_INSTANCE   instance path of park_core in the SAIF files, e.g. tb_park_core/dut
#   WORKLOADS       list of {name saif_path} pairs (may be empty)
#   OUT_DIR         directory for the reports
#
# Environment: SAED32_ROOT.  Every number written here is an ESTIMATE:
# post-synthesis netlist, wire-load parasitics, slow corner, no clock tree.

foreach required {NETLIST SDC LIB_NAME SAIF_INSTANCE WORKLOADS OUT_DIR} {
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

set lib_db_dir [file join $::env(SAED32_ROOT) lib stdcell_rvt db_nldm]
set_app_var search_path    [concat [list . $lib_db_dir] $search_path]
set_app_var target_library [list ${LIB_NAME}.db]
set_app_var link_library   [concat [list *] $target_library]
file mkdir $OUT_DIR

must read_verilog -netlist $NETLIST
current_design park_core
must link
# The SDC of the synthesis run sets the operating conditions, the wire-load
# model and mode, the clock, driving cells and output loads.
must read_sdc $SDC
# A net with more loads than high_fanout_net_threshold (default 1000) gets a
# placeholder capacitance instead of wire-load and pin capacitance.  The clock
# net of a core with more flip-flops than that is such a net, so the special
# case is turned off: every net is modelled the same way.
set_app_var high_fanout_net_threshold 0
redirect [file join $OUT_DIR design.rpt] { report_design -nosplit }
redirect [file join $OUT_DIR area.rpt]   { report_area -nosplit }
redirect [file join $OUT_DIR wire_load.rpt] { report_wire_load -nosplit }

redirect [file join $OUT_DIR power_vectorless.rpt] {
    puts "ESTIMATE: vectorless power, DC default switching activity"
    puts "power_default_toggle_rate        = [get_app_var power_default_toggle_rate]"
    puts "power_default_static_probability = [get_app_var power_default_static_probability]"
    report_power -nosplit
}
# The synthesis run's own estimate (results/synth) came out of the compile
# session; on the reloaded netlist DC's default (low) propagation effort gives
# different internal activities, medium effort is reported as well.
redirect [file join $OUT_DIR power_vectorless_medium.rpt] {
    puts "ESTIMATE: vectorless power, DC default switching activity, analysis effort medium"
    report_power -nosplit -analysis_effort medium
}

# Switching power of every net driven by an input port, clock and data.
proc report_input_nets {file} {
    redirect $file {
        report_power -net -include_input_nets -nosplit -only [get_nets -of_objects [all_inputs]]
    }
}

# Capacitance of each clock net: the total DC uses (wire-load wire plus pins)
# and the sum over its leaf load pins.
set fh [open [file join $OUT_DIR clock_nets.rpt] w]
foreach_in_collection port [get_attribute [get_clocks] sources] {
    set net  [get_nets -of_objects $port]
    set pins [get_pins -of_objects $net -leaf -filter "direction==in"]
    set pin_cap 0.0
    foreach_in_collection pin $pins {
        set pin_cap [expr {$pin_cap + [get_attribute $pin pin_capacitance_max]}]
    }
    puts $fh [format "clock_net %s port %s load_pins %d total_capacitance_max_ff %.4f pin_capacitance_max_ff %.4f" \
        [get_object_name $net] [get_object_name $port] [sizeof_collection $pins] \
        [get_attribute $net total_capacitance_max] $pin_cap]
}
close $fh
report_input_nets [file join $OUT_DIR input_nets_vectorless.rpt]

foreach workload $WORKLOADS {
    lassign $workload name saif
    reset_switching_activity
    redirect [file join $OUT_DIR read_saif_${name}.log] {
        must read_saif -input $saif -instance_name $SAIF_INSTANCE -verbose
    }
    redirect [file join $OUT_DIR saif_${name}.rpt] { report_saif -hier -missing }
    redirect [file join $OUT_DIR power_${name}.rpt] {
        puts "ESTIMATE: power from gate-level switching activity (SAIF $name)"
        report_power -nosplit
    }
    redirect [file join $OUT_DIR power_hier_${name}.rpt] { report_power -hierarchy -nosplit }
    report_input_nets [file join $OUT_DIR input_nets_${name}.rpt]
}

set fh [open [file join $OUT_DIR run_info.txt] w]
puts $fh "dc_version=$sh_product_version"
puts $fh "library=$LIB_NAME"
puts $fh "saif_instance=$SAIF_INSTANCE"
puts $fh "workloads=[llength $WORKLOADS]"
puts $fh "status=done"
close $fh
exit 0
