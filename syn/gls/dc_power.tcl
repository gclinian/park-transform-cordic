# dc_power.tcl -- power of one synthesised park_core netlist with Design
# Compiler: DC's vectorless estimate (the same analysis as power.rpt of the
# synthesis run, as a check that this session reproduces the synthesis
# environment) and one analysis per SAIF file of gate-level switching activity.
#
# report_power leaves out the switching power of nets driven by input ports,
# and the clock net is one of them: the charging of the flip-flops' clock pins
# and of the clock wire.  Every analysis therefore also writes the power of
# each input-port net (report_power -net -include_input_nets), and
# clock_nets.rpt gives the capacitance of each clock net: the attribute
# total_capacitance_max (wire-load wire plus the pins' nominal capacitance),
# the sum of the pins' nominal capacitance, and report_net's table, whose
# LoadUR column (the pins at the upper end of their rise-capacitance range)
# is the load report_power charges.
#
# Every leaf cell is also put into exactly one part (parts.rpt), and each
# workload's power is reported per part (parts_<workload>.rpt), so that
# energy can be attributed to multipliers, rotation chain, input logic,
# registers and so on in cores whose hierarchy does not separate them.  The
# logic parts reuse the cones of syn/dc_synth.tcl (cones.rpt), taken in a
# fixed order so that a cell in several cones is counted once:
#   multipliers      fan-in of u_dp's product registers, inside u_dp
#   datapath_sums    fan-in of u_dp's u/v registers
#   result_logic     fan-in of the register after the rotation (out_cos,
#                    out_sin and their aligned copies; a rotator's u, v):
#                    post-rotation and, where it holds, its multiplexers
#   rotation_logic   first the rotation loop: the fan-in of the rotation
#                    registers that is also in their fan-out, i.e. the
#                    micro-rotation chain and, in a folded core, the
#                    multiplexers that load either the next rotation state or
#                    a new request (they are in the fan-out of the pins too,
#                    and would otherwise count as input logic in a folded
#                    rotator, whose rotation registers load the scaled input,
#                    but as rotation logic in a folded engine)
#   input_logic      fan-out of the x, y and theta pins up to the first
#                    registers: ROMs, z0 and quadrant, a rotator's gain
#                    multipliers and quarter turn
#   rotation_logic   then the rest of the rotation registers' fan-in (a
#                    pipelined core's stage logic fed by other registers)
#   other_logic      the rest (control)
# and the flip-flops by name: datapath_registers (u_dp), result_register,
# rotation_registers, other_registers (control, held and pipeline copies of
# the transaction, the LUT's first stage).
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
    redirect -variable net_table { report_net -nosplit $net }
    puts $fh $net_table
}
close $fh
report_input_nets [file join $OUT_DIR input_nets_vectorless.rpt]

# ---- partition of the leaf cells (see the head of this file) ---------------
proc flops_matching {patterns} {
    set out {}
    foreach p $patterns {
        set out [add_to_collection -unique $out \
                     [get_cells -quiet -hierarchical -filter "is_sequential==true && full_name=~$p"]]
    }
    return $out
}
proc data_pins {cells} {
    if {[sizeof_collection $cells] == 0} { return {} }
    return [get_pins -of_objects $cells -filter "pin_direction==in && is_clock_pin!=true"]
}
proc fanin_logic {pins {within ""}} {
    if {[sizeof_collection $pins] == 0} { return {} }
    set cells [filter_collection [all_fanin -to $pins -flat -only_cells] "is_sequential!=true"]
    if {$within ne ""} { set cells [filter_collection $cells "full_name=~${within}*"] }
    return $cells
}
proc fanout_logic {ports} {
    if {[sizeof_collection $ports] == 0} { return {} }
    return [filter_collection [all_fanout -from $ports -flat -only_cells] "is_sequential!=true"]
}
set leaf_cells [get_cells -hierarchical -filter "is_hierarchical==false"]
set flops_left [filter_collection $leaf_cells "is_sequential==true"]
set logic_left [filter_collection $leaf_cells "is_sequential!=true"]
set PARTS {}
# Take the cells of $cells that no earlier part took, as part $label (added
# to that part when an earlier call created it).
proc take_part {label kind cells} {
    global PARTS flops_left logic_left
    set pool [expr {$kind eq "flip-flops" ? "flops_left" : "logic_left"}]
    upvar #0 $pool left
    set mine {}
    if {[sizeof_collection $cells] > 0 && [sizeof_collection $left] > 0} {
        set mine [remove_from_collection -intersect $left $cells]
        set left [remove_from_collection $left $mine]
    }
    set index [lsearch -index 0 -exact $PARTS $label]
    if {$index < 0} {
        lappend PARTS [list $label $kind $mine]
    } else {
        set earlier [lindex $PARTS $index 2]
        set merged [expr {[sizeof_collection $earlier] == 0 ? $mine :
                          [add_to_collection -unique $earlier $mine]}]
        lset PARTS $index [list $label $kind $merged]
    }
}
set dp_products [flops_matching {u_dp/p_*_reg*}]
set dp_outputs  [flops_matching {u_dp/u_reg* u_dp/v_reg*}]
set result_regs [flops_matching {*u_trig/out_cos_reg* *u_trig/out_sin_reg* *u_trig/out_mode_reg*
                                 *u_trig/out_x_reg* *u_trig/out_y_reg* *u_rot/u_reg* *u_rot/v_reg*}]
set rotation_regs [flops_matching {*u_*/rot*_reg*}]
set rotation_fanin [fanin_logic [data_pins $rotation_regs]]
set rotation_loop {}
if {[sizeof_collection $rotation_fanin] > 0} {
    set rotation_fanout [fanout_logic [get_pins -of_objects $rotation_regs -filter "pin_direction==out"]]
    if {[sizeof_collection $rotation_fanout] > 0} {
        set rotation_loop [remove_from_collection -intersect $rotation_fanin $rotation_fanout]
    }
}
take_part multipliers    logic [fanin_logic [data_pins $dp_products] u_dp/]
take_part datapath_sums  logic [fanin_logic [data_pins $dp_outputs]]
take_part result_logic   logic [fanin_logic [data_pins $result_regs]]
take_part rotation_logic logic $rotation_loop
take_part input_logic    logic [fanout_logic [get_ports -quiet {x[*] y[*] theta[*]}]]
take_part rotation_logic logic $rotation_fanin
take_part other_logic    logic $logic_left
take_part datapath_registers flip-flops [flops_matching {u_dp/*}]
take_part result_register    flip-flops $result_regs
take_part rotation_registers flip-flops $rotation_regs
take_part other_registers    flip-flops $flops_left
set fh [open [file join $OUT_DIR parts.rpt] w]
puts $fh "# part kind cells area_um2 (every leaf cell in exactly one part)"
foreach part $PARTS {
    lassign $part label kind cells
    set area 0.0
    foreach_in_collection c $cells {
        # Constant pseudo-cells (Logic0, Logic1) have no area and no power.
        set a [get_attribute -quiet $c area]
        if {$a ne ""} { set area [expr {$area + $a}] }
    }
    puts $fh [format "part %s kind %s cells %d area_um2 %.4f" $label $kind [sizeof_collection $cells] $area]
}
puts $fh [format "leaf_cells %d" [sizeof_collection $leaf_cells]]
close $fh

# Power of each part: the Totals line of report_power -cell over its cells.
# Each report_power propagates the activity again, at the default (low)
# effort, so the parts add up to the report_power run just before them.
proc report_parts {file} {
    global PARTS
    set fh [open $file w]
    foreach part $PARTS {
        lassign $part label kind cells
        set totals ""
        if {[sizeof_collection $cells] > 0} {
            redirect -variable text { report_power -cell -nosplit -only $cells }
            foreach line [split $text "\n"] {
                if {[string match "Totals*" $line]} { set totals $line }
            }
        }
        puts $fh "part $label kind $kind cells [sizeof_collection $cells] | $totals"
    }
    close $fh
}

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
    report_parts [file join $OUT_DIR parts_${name}.rpt]
}

set fh [open [file join $OUT_DIR run_info.txt] w]
puts $fh "dc_version=$sh_product_version"
puts $fh "library=$LIB_NAME"
puts $fh "saif_instance=$SAIF_INSTANCE"
puts $fh "workloads=[llength $WORKLOADS]"
puts $fh "status=done"
close $fh
exit 0
