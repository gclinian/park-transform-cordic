# icc_flow.tcl -- place and route of one synthesised park_core netlist with
# Synopsys IC Compiler (Milkyway flow) on the SAED 32 nm 1P9M RVT library.
#
# Every configuration and every clock period goes through this one script, so
# floorplan rules, power plan, placement, clock-tree synthesis, routing,
# optimisation, filler insertion and extraction are identical by construction;
# only the variables below change between runs.  Settings are documented in
# results/pnr/README.md and repeated in the run record (run_info.txt).
#
# Variables, set before this script runs (icc_shell -x "set NAME value; ..."):
#   CONFIG       configuration name from params/manifest.json, e.g. lut256
#   PERIOD_NS    clock period of the run (recorded; the clock itself comes from SDC)
#   NETLIST      gate-level Verilog netlist written by syn/dc_synth.tcl
#   SDC          the run's constraints: DC's SDC with the clock period and the I/O
#                delays rescaled to PERIOD_NS by pnr/run_pnr.py
#   OUT_DIR      directory for reports, exports and the run record
#   IMPL_MARGIN_NS (optional) overrides the implementation margin below
#   PROBE_HOLD_MARGIN_NS, PROBE_DRV_SCALE (optional, pnr/probe_flow.py only)
#                override the hold margin and both design-rule scales below
# Environment: SAED32_ROOT.
#
# Stage of every number produced here: post-route, after filler insertion,
# parasitics extracted from TLU+, propagated clock.  Two corners (min/max
# analysis, bc_wc): setup and design rules on the slow corner (NLDM
# ss0p95v125c, Cmax), hold on the fast corner (NLDM ff1p16vn40c, Cmin).

set run_start [clock seconds]

foreach required {CONFIG PERIOD_NS NETLIST SDC OUT_DIR} {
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

# Seconds spent in each step, written to the run record.
set step_times {}
proc step {name script} {
    global step_times
    set t0 [clock seconds]
    puts "PARK-STEP: begin $name"
    uplevel 1 $script
    lappend step_times $name [expr {[clock seconds] - $t0}]
    puts "PARK-STEP: end $name"
}

# ---------------------------------------------------------------------------
# Flow settings shared by every run.  Change them here and nowhere else.
# ---------------------------------------------------------------------------
set LIB_NAME        saed32rvt_ss0p95v125c       ;# slow corner (setup, design rules): same library and corner as synthesis
set MIN_LIB_NAME    saed32rvt_ff1p16vn40c       ;# fast corner (hold): 1.16 V, -40 C, the opposite PVT extreme of ss0p95v125c
set TECH_FILE       saed32nm_1p9m_mw.tf         ;# Milkyway technology file of the EDK
set MW_REF_LIB      saed32nm_rvt_1p9m           ;# Milkyway reference library (FRAM views)
set TLUPLUS_MAX     saed32nm_1p9m_Cmax.tluplus  ;# extraction corner of the slow corner
set TLUPLUS_MIN     saed32nm_1p9m_Cmin.tluplus  ;# extraction corner of the fast corner
set TLUPLUS_MAP     saed32nm_tf_itf_tluplus.map ;# technology-file to ITF layer names
set UTIL            0.60                        ;# target core utilisation (cell area / core area)
set ASPECT          1.00                        ;# target core aspect ratio (height / width)
set IO2CORE_UM      6.0                         ;# core edge to die edge (room for the ring)
set RING_WIDTH_UM   1.0                         ;# VDD and VSS ring width
set RING_OFFSET_UM  1.0                         ;# core edge to inner ring
set RING_H_LAYER    M3                          ;# horizontal ring sides
set RING_V_LAYER    M2                          ;# vertical ring sides (M1 rails end on them)
set PIN_LAYERS      {M3}                        ;# I/O terminals, inputs left edge, outputs right edge
set FILLERS         {SHFILL128_RVT SHFILL64_RVT SHFILL3_RVT SHFILL2_RVT SHFILL1_RVT} ;# fillers without metal
set TIE_HIGH        TIEH_RVT                    ;# tie-high cell for constant-1 cell inputs
set TIE_LOW         TIEL_RVT                    ;# tie-low cell for constant-0 cell inputs
set MARGIN_NS       0.05                        ;# implementation margin: extra setup uncertainty while IC Compiler optimises
set HOLD_MARGIN_NS  0.02                        ;# implementation margin: hold uncertainty while IC Compiler fixes hold
set DRV_CAP_SCALE   0.80                        ;# IC Compiler fixes max capacitance to this fraction of the library limits
set DRV_TRAN_SCALE  0.90                        ;# IC Compiler fixes max transition to this fraction of the library limits

# Probe runs of pnr/probe_flow.py only (never set by run_pnr.py): another
# technology file, a script that replaces the power-plan step, another hold
# margin or design-rule scale.  All are written to the run record, so a probe
# can never pass for a flow run.
set probe_settings {}
if {[info exists IMPL_MARGIN_NS]} {
    set MARGIN_NS $IMPL_MARGIN_NS
}
if {[info exists PROBE_TECH_FILE]} {
    set TECH_FILE $PROBE_TECH_FILE
    lappend probe_settings "tech_file=$PROBE_TECH_FILE"
}
if {[info exists PROBE_POWERPLAN]} {
    lappend probe_settings "powerplan=[file tail $PROBE_POWERPLAN]"
}
if {[info exists PROBE_HOLD_MARGIN_NS]} {
    set HOLD_MARGIN_NS $PROBE_HOLD_MARGIN_NS
    lappend probe_settings "hold_margin_ns=$PROBE_HOLD_MARGIN_NS"
}
if {[info exists PROBE_DRV_SCALE]} {
    set DRV_CAP_SCALE $PROBE_DRV_SCALE
    set DRV_TRAN_SCALE $PROBE_DRV_SCALE
    lappend probe_settings "drv_scale=$PROBE_DRV_SCALE"
}

set saed $::env(SAED32_ROOT)
set lib_db_dir [file join $saed lib stdcell_rvt db_nldm]
set tf_path    [file join $saed tech milkyway $TECH_FILE]
set ref_path   [file join $saed lib stdcell_rvt milkyway $MW_REF_LIB]
set tlu_max    [file join $saed tech star_rcxt $TLUPLUS_MAX]
set tlu_min    [file join $saed tech star_rcxt $TLUPLUS_MIN]
set tlu_map    [file join $saed tech star_rcxt $TLUPLUS_MAP]
set slow_oc    [regsub {^saed32rvt_} $LIB_NAME {}]     ;# operating-condition names inside the libraries
set fast_oc    [regsub {^saed32rvt_} $MIN_LIB_NAME {}]

file mkdir $OUT_DIR
set rpt_dir [file join $OUT_DIR reports]
file mkdir $rpt_dir

set_app_var search_path       [concat [list . $lib_db_dir] $search_path]
set_app_var target_library    [list ${LIB_NAME}.db]
set_app_var link_library      [concat [list *] $target_library]
# Min/max analysis: every cell of the slow library has its fast-corner version.
set_min_library ${LIB_NAME}.db -min_version ${MIN_LIB_NAME}.db

# ---------------------------------------------------------------------------
# Design import
# ---------------------------------------------------------------------------
step import {
    must create_mw_lib -technology $tf_path -mw_reference_library [list $ref_path] \
        -bus_naming_style {[%d]} -open park_core.mw
    must set_tlu_plus_files -max_tluplus $tlu_max -min_tluplus $tlu_min -tech2itf_map $tlu_map
    must import_designs -format verilog -top park_core -cel park_core [list $NETLIST]
    must link
    must read_sdc $SDC
    # the SDC names the slow corner only; setup uses it, hold the fast corner
    must set_operating_conditions -analysis_type bc_wc -max $slow_oc -max_library $LIB_NAME \
        -min $fast_oc -min_library $MIN_LIB_NAME
    redirect [file join $rpt_dir check_tlu_plus.rpt] { check_tlu_plus_files }
    redirect [file join $rpt_dir check_physical_design_init.rpt] { check_physical_design -stage pre_place_opt }
}

# Hold is checked and fixed on the fast corner (min analysis of bc_wc).
set_fix_hold [all_clocks]

# Design-rule margin.  PrimeTime checks max capacitance with the upper end of
# each input pin's capacitance range in the library (rise/fall_capacitance_range),
# IC Compiler with the nominal pin capacitance, up to 35 % lower; with the
# library limits IC Compiler leaves nets that PrimeTime reports as max
# capacitance (and a few as max transition) violations (results/pnr/README.md,
# "Design rules and hold").  So IC Compiler works to scaled limits of the slow library
# (in memory only); PrimeTime signs off with the library limits unchanged.
proc scale_lib_limit {lib attr factor} {
    set n 0
    foreach_in_collection lp [get_lib_pins $lib/*/*] {
        set limit [get_attribute -quiet $lp $attr]
        if {$limit ne ""} {
            set_attribute -quiet $lp $attr [expr {$factor * $limit}]
            incr n
        }
    }
    return $n
}
set drv_cap_pins  [scale_lib_limit $LIB_NAME max_capacitance $DRV_CAP_SCALE]
set drv_tran_pins [scale_lib_limit $LIB_NAME max_transition $DRV_TRAN_SCALE]
if {$drv_cap_pins == 0 || $drv_tran_pins == 0} {
    puts "PARK-ERROR: no library pin limits scaled ($drv_cap_pins max_capacitance, $drv_tran_pins max_transition)"
    exit 4
}

# Implementation margin.  IC Compiler optimises until its own estimate shows
# zero slack; after clock-tree synthesis and routing, and in PrimeTime, that
# ends a few tens of ps either side of zero (README, "Implementation margin").  So IC Compiler
# works to the SDC's setup uncertainty plus MARGIN_NS; PrimeTime signs off
# with the SDC's value unchanged.
set sdc_text [read [set fh [open $SDC r]]]
close $fh
if {![regexp {set_clock_uncertainty -setup ([0-9.]+)} $sdc_text -> SDC_SETUP_UNCERTAINTY]} {
    puts "PARK-ERROR: no setup uncertainty in $SDC"
    exit 4
}
set IMPL_SETUP_UNCERTAINTY [expr {$SDC_SETUP_UNCERTAINTY + $MARGIN_NS}]
set_clock_uncertainty -setup $IMPL_SETUP_UNCERTAINTY [all_clocks]
# Hold margin, for the same reason on the fast corner: without it a hold path
# IC Compiler fixed to +0.001 ns ended at -0.007 ns in PrimeTime (pipe14 at
# 1.9 ns), whose capture clock path is 8 ps later than IC Compiler's; PrimeTime
# times the early (launch) and late (capture) clock nets with the lower and
# upper ends of the pins' capacitance ranges (results/pnr/README.md, "Design
# rules and hold").  The SDC has no hold uncertainty; PrimeTime signs off with none.
if {[regexp {set_clock_uncertainty -hold ([0-9.]+)} $sdc_text -> SDC_HOLD_UNCERTAINTY]} {
    puts "PARK-ERROR: the SDC sets a hold uncertainty; the hold margin assumes none"
    exit 4
}
set_clock_uncertainty -hold $HOLD_MARGIN_NS [all_clocks]

# I/O pin shapes: minimum width of the pin layer and the depth (into the core)
# that gives them the layer's minimum area, both from the technology file.
# The default pin is a minimum-width square (0.056 x 0.056 um on M3,
# 0.0031 um^2), below M3's minimum area (0.016 um^2): verify_lvs reported it
# as an area error on every pin no wire covers (lut256 leaves theta[5:0]
# unconnected; results/pnr/README.md, "Sign-off checks").
proc layer_rule {tf_path layer rule} {
    set fh [open $tf_path r]
    set text [read $fh]
    close $fh
    if {![regexp "Layer\\s+\"$layer\"\\s*\\{(\[^\}\]*)\\}" $text -> body]
        || ![regexp "\\m$rule\\s*=\\s*(\[0-9.\]+)" $body -> value]} {
        puts "PARK-ERROR: no $rule for layer $layer in $tf_path"
        exit 4
    }
    return $value
}
set pin_layer [lindex $PIN_LAYERS 0]
set PIN_WIDTH_UM [layer_rule $tf_path $pin_layer minWidth]
set pin_min_area [layer_rule $tf_path $pin_layer minArea]
# rounded up to the 0.001 um grid of the technology file (gridResolution 1, lengthPrecision 1000)
set PIN_DEPTH_UM [expr {ceil($pin_min_area / $PIN_WIDTH_UM * 1000.0) / 1000.0}]
if {$PIN_WIDTH_UM * $PIN_DEPTH_UM < $pin_min_area} {
    puts "PARK-ERROR: pin $PIN_WIDTH_UM x $PIN_DEPTH_UM um is below the minimum area $pin_min_area um^2"
    exit 4
}

# ---------------------------------------------------------------------------
# Floorplan: one utilisation and aspect ratio for every configuration.
# Inputs on the left edge, outputs on the right edge, in port order.
# ---------------------------------------------------------------------------
step floorplan {
    derive_pg_connection -power_net VDD -power_pin VDD -ground_net VSS -ground_pin VSS
    derive_pg_connection -power_net VDD -ground_net VSS -tie
    must create_floorplan -control_type aspect_ratio -core_aspect_ratio $ASPECT \
        -core_utilization $UTIL -start_first_row \
        -left_io2core $IO2CORE_UM -right_io2core $IO2CORE_UM \
        -bottom_io2core $IO2CORE_UM -top_io2core $IO2CORE_UM
    set order 1
    foreach_in_collection p [get_ports -filter "direction==in"] {
        set_pin_physical_constraints -pin_name [get_object_name $p] -side 1 \
            -layers $PIN_LAYERS -width $PIN_WIDTH_UM -depth $PIN_DEPTH_UM -order $order
        incr order
    }
    set order 1
    foreach_in_collection p [get_ports -filter "direction==out"] {
        set_pin_physical_constraints -pin_name [get_object_name $p] -side 3 \
            -layers $PIN_LAYERS -width $PIN_WIDTH_UM -depth $PIN_DEPTH_UM -order $order
        incr order
    }
    must place_fp_pins -block_level [get_ports *]
}

# ---------------------------------------------------------------------------
# Power plan: standard-cell rails on M1 (follow pins) between a VDD/VSS ring
# around the core.  The rails end on the vertical ring sides (M2, one via
# layer); there are no straps across the core.  Why: with this technology file
# IC Compiler drops every stacked power via from the M1 rails up to a strap
# layer, leaving the rails floating, and straps on M2 itself block the most used
# signal layer (results/pnr/README.md, "Power plan", and probes.csv).
# ---------------------------------------------------------------------------
step powerplan {
    if {[info exists PROBE_POWERPLAN]} {
        source $PROBE_POWERPLAN
    } else {
        must create_rectangular_rings -nets {VDD VSS} -around core \
            -left_offset $RING_OFFSET_UM -right_offset $RING_OFFSET_UM \
            -bottom_offset $RING_OFFSET_UM -top_offset $RING_OFFSET_UM \
            -left_segment_layer $RING_V_LAYER -right_segment_layer $RING_V_LAYER \
            -bottom_segment_layer $RING_H_LAYER -top_segment_layer $RING_H_LAYER \
            -left_segment_width $RING_WIDTH_UM -right_segment_width $RING_WIDTH_UM \
            -bottom_segment_width $RING_WIDTH_UM -top_segment_width $RING_WIDTH_UM
        must preroute_standard_cells -nets {VDD VSS} -connect horizontal -fill_empty_rows
    }
}

# ---------------------------------------------------------------------------
# Placement with timing-driven optimisation.  Constant cell inputs are then
# driven by tie cells (the library marks TIEH/TIEL dont_use, so neither DC nor
# place_opt instantiates them on their own).  A constant output port (in_ready
# of the LUT and pipelined engines) stays connected to the power net by
# derive_pg_connection -tie.
# ---------------------------------------------------------------------------
step place {
    must place_opt
    suppress_message APL-017   ;# one line per cell without a tied input
    must connect_tie_cells -objects [get_cells -hierarchical -filter "is_hierarchical==false"] \
        -obj_type cell_inst -tie_high_lib_cell $TIE_HIGH -tie_low_lib_cell $TIE_LOW
    unsuppress_message APL-017
    must legalize_placement -incremental
    redirect [file join $rpt_dir place_timing.rpt] { report_timing -delay_type max -significant_digits 3 -nosplit }
    redirect [file join $rpt_dir place_qor.rpt] { report_qor }
}

# ---------------------------------------------------------------------------
# Clock tree synthesis, clock routing, post-CTS optimisation with hold fixing.
# ---------------------------------------------------------------------------
step cts {
    must clock_opt -only_cts -no_clock_route
    set_propagated_clock [all_clocks]
    must clock_opt -only_psyn -no_clock_route
    must route_zrt_group -all_clock_nets
    redirect [file join $rpt_dir cts_timing.rpt] { report_timing -delay_type max -significant_digits 3 -nosplit }
    redirect [file join $rpt_dir cts_qor.rpt] { report_qor }
}

# ---------------------------------------------------------------------------
# Routing and post-route optimisation, fillers, final DRC repair.
# ---------------------------------------------------------------------------
step route {
    must route_opt
}

step finish {
    must insert_stdcell_filler -cell_without_metal $FILLERS \
        -connect_to_power VDD -connect_to_ground VSS
    derive_pg_connection -power_net VDD -power_pin VDD -ground_net VSS -ground_pin VSS
    route_zrt_eco
    redirect [file join $rpt_dir route_drc.rpt] { verify_zrt_route }
    redirect [file join $rpt_dir pg_check.rpt] { verify_pg_nets }
    redirect [file join $rpt_dir lvs.rpt] { verify_lvs -ignore_floating_port -ignore_floating_net }
}

# ---------------------------------------------------------------------------
# Extraction and reports.
# ---------------------------------------------------------------------------
step reports {
    extract_rc
    redirect [file join $rpt_dir timing_max.rpt] {
        report_timing -delay_type max -max_paths 10 -nworst 1 -input_pins -nets \
            -transition_time -capacitance -significant_digits 3 -nosplit
    }
    redirect [file join $rpt_dir timing_min.rpt] {
        report_timing -delay_type min -max_paths 10 -nworst 1 -input_pins -nets \
            -transition_time -capacitance -significant_digits 3 -nosplit
    }
    redirect [file join $rpt_dir qor.rpt]         { report_qor }
    redirect [file join $rpt_dir constraints.rpt] { report_constraint -all_violators -nosplit -significant_digits 3 }
    redirect [file join $rpt_dir area.rpt]        { report_area -nosplit }
    redirect [file join $rpt_dir area_hier.rpt]   { report_area -hierarchy -nosplit }
    redirect [file join $rpt_dir design_physical.rpt] { report_design -physical }
    redirect [file join $rpt_dir clock_tree.rpt]  { report_clock_tree -summary }
    redirect [file join $rpt_dir clock_timing.rpt] { report_clock_timing -type skew -significant_digits 3 }
    redirect [file join $rpt_dir power.rpt] {
        puts "ESTIMATE, NOT A MEASUREMENT: vectorless power (default switching activity),"
        puts "extracted parasitics, propagated clock tree, no SAIF/VCD."
        puts "power_default_toggle_rate        = [get_app_var power_default_toggle_rate]"
        puts "power_default_static_probability = [get_app_var power_default_static_probability]"
        report_power -nosplit
    }
}

# One line per standard cell: name, reference, area, sequential flag and
# clock-tree flag (a non-sequential cell in the clock network, i.e. a buffer or
# inverter that clock-tree synthesis inserted).  Physical-only cells (fillers)
# are summed per reference.  parse_pnr.py derives every area by block and by
# class from this table and checks it against report_area and report_qor.
proc write_cell_table {path} {
    set clock_cells [dict create]
    foreach_in_collection c [all_fanout -clock_tree -flat -only_cells] {
        if {[get_attribute $c is_sequential] ne "true"} {
            dict set clock_cells [get_object_name $c] 1
        }
    }
    set fill_count [dict create]
    set fill_area [dict create]
    set fh [open $path w]
    puts $fh "# name ref_name area_um2 sequential clock_tree"
    foreach_in_collection c [get_cells -hierarchical -all -filter "is_hierarchical==false"] {
        set name [get_object_name $c]
        set ref  [get_attribute $c ref_name]
        set area [get_attribute $c area]
        if {[get_attribute $c is_physical_only] eq "true"} {
            dict incr fill_count $ref
            set old [expr {[dict exists $fill_area $ref] ? [dict get $fill_area $ref] : 0.0}]
            dict set fill_area $ref [expr {$old + $area}]
            continue
        }
        set seq [expr {[get_attribute $c is_sequential] eq "true" ? 1 : 0}]
        puts $fh [format "%s %s %.6f %d %d" $name $ref $area $seq [dict exists $clock_cells $name]]
    }
    foreach ref [lsort [dict keys $fill_count]] {
        puts $fh [format "#physical_only %s %d %.6f" $ref [dict get $fill_count $ref] [dict get $fill_area $ref]]
    }
    close $fh
    return 1
}

step export {
    must write_cell_table [file join $OUT_DIR cell_table.txt]
    save_mw_cel -as park_core_routed
    must write_def -output [file join $OUT_DIR park_core.def] -version 5.7 \
        -components -pins -nets -routed_nets -specialnets -rows_tracks_gcells
    must write_verilog -no_physical_only_cells -no_core_filler_cells -no_tap_cells \
        [file join $OUT_DIR park_core_pnr.v]
    must write_sdf -version 2.1 -context verilog [file join $OUT_DIR park_core_pnr.sdf]
    # min/max extraction: writes park_core_pnr.spef.max (Cmax) and park_core_pnr.spef.min (Cmin)
    must write_parasitics -output [file join $OUT_DIR park_core_pnr.spef] -no_name_mapping
    foreach corner {max min} {
        if {![file exists [file join $OUT_DIR park_core_pnr.spef.$corner]]} {
            puts "PARK-ERROR: park_core_pnr.spef.$corner was not written"
            exit 5
        }
    }
    must write_sdc [file join $OUT_DIR park_core_pnr.sdc]
}

set fh [open [file join $OUT_DIR run_info.txt] w]
puts $fh "config=$CONFIG"
puts $fh "period_ns=$PERIOD_NS"
puts $fh "icc_version=$sh_product_version"
puts $fh "library=$LIB_NAME"
puts $fh "min_library=$MIN_LIB_NAME"
puts $fh "tech_file=$TECH_FILE"
puts $fh "mw_reference_library=$MW_REF_LIB"
puts $fh "tluplus_max=$TLUPLUS_MAX"
puts $fh "tluplus_min=$TLUPLUS_MIN"
puts $fh "drv_cap_scale=$DRV_CAP_SCALE"
puts $fh "drv_tran_scale=$DRV_TRAN_SCALE"
puts $fh "drv_scaled_pins=$drv_cap_pins max_capacitance, $drv_tran_pins max_transition"
puts $fh "power_plan=rails M1, ring $RING_V_LAYER/$RING_H_LAYER width $RING_WIDTH_UM"
puts $fh "util_target=$UTIL"
puts $fh "aspect_target=$ASPECT"
puts $fh "pin_layer=$pin_layer"
puts $fh "pin_width_um=$PIN_WIDTH_UM"
puts $fh "pin_depth_um=$PIN_DEPTH_UM"
puts $fh "pin_min_area_um2=$pin_min_area"
puts $fh "sdc_setup_uncertainty_ns=$SDC_SETUP_UNCERTAINTY"
puts $fh "impl_margin_ns=$MARGIN_NS"
puts $fh "impl_setup_uncertainty_ns=$IMPL_SETUP_UNCERTAINTY"
puts $fh "impl_hold_margin_ns=$HOLD_MARGIN_NS"
foreach s $probe_settings { puts $fh "probe_$s" }
foreach {k t} $step_times { puts $fh "step_seconds_$k=$t" }
puts $fh "icc_seconds=[expr {[clock seconds] - $run_start}]"
puts $fh "status=done"
close $fh
exit 0
