# dc_synth.tcl -- synthesis and timing of one park_core configuration with
# Synopsys Design Compiler on the SAED 32 nm RVT library (SPEC.md section 3,
# "Resource cost").  Every configuration and every clock period goes through
# this one script, so tool, target, constraints, top-level boundary and
# mapping settings are identical by construction; only the variables below
# change between runs.
#
# Variables, set before this script runs (dc_shell -x "set NAME value; ..."):
#   CONFIG         configuration name from params/manifest.json, e.g. lut256
#   ARCH           0 LUT, 1 folded CORDIC, 2 pipelined CORDIC, 3 folded rotator,
#                  4 pipelined rotator (docs/DESIGN.md section 9)
#   LUT_BITS       log2 of the quarter-wave intervals (used when ARCH = 0)
#   N_ITER         CORDIC micro-rotations (used when ARCH = 1 .. 4)
#   UNROLL         micro-rotations per clock (used when ARCH = 1 .. 4; 1 = baseline)
#   HOLD_COEF      optional, default 1: the folded cores' register after the
#                  rotation loads only with a result (docs/DESIGN.md 3.5, 9.2);
#                  0 synthesises the every-edge loading, to measure what the
#                  hold saves (used when ARCH = 1, 3)
#   CONSTRAIN_INPUTS  optional, default 1.  0 declares every path that starts
#                  at a data input false (set_false_path -from), so only the
#                  register-to-register and output paths constrain the clock:
#                  an ablation that measures how fast a core's own stages
#                  could run when the input-to-register path is not the limit
#                  (docs/DESIGN.md section 9.2).  With the default the script
#                  compiles exactly what it compiled before this variable.
#   PERIOD_NS      clock period constraint in ns
#   RTL_ROOT       directory holding rtl/files.f; the paths in it are relative to RTL_ROOT
#   OUT_DIR        directory for reports, run record and netlist
#   WRITE_NETLIST  1: also write the gate-level netlist, SDF and SDC
#
# The working directory is the run directory (WORK library, command.log).
# Environment: SAED32_ROOT (library root).
#
# Stage of every timing number produced here: post-synthesis, pre-layout,
# static timing on the NLDM slow corner ss0p95v125c, ideal clock network,
# one fixed wire-load model (WIRE_LOAD_MODEL in "top" mode).  The library's
# operating conditions select the best_case_tree interconnect: the wire-load
# model adds net capacitance to each driver's load but no wire resistance,
# so nets have no RC delay of their own.

set run_start [clock seconds]

if {![info exists HOLD_COEF]} { set HOLD_COEF 1 }
if {![info exists CONSTRAIN_INPUTS]} { set CONSTRAIN_INPUTS 1 }
foreach required {CONFIG ARCH LUT_BITS N_ITER UNROLL PERIOD_NS RTL_ROOT OUT_DIR WRITE_NETLIST} {
    if {![info exists $required]} {
        puts "PARK-ERROR: variable $required is not set"
        exit 2
    }
}

# Stop at the first failing step instead of carrying on with a broken design.
proc must {args} {
    if {[catch {uplevel 1 $args} result] || $result == 0} {
        puts "PARK-ERROR: '[lindex $args 0]' failed: $result"
        exit 3
    }
    return $result
}

# ---------------------------------------------------------------------------
# Flow settings shared by every run.  Each value is documented in
# results/synth/README.md; change them here and nowhere else.
# ---------------------------------------------------------------------------
set LIB_NAME           saed32rvt_ss0p95v125c   ;# slow corner: SS, 0.95 V, 125 C
set OPERATING_COND     ss0p95v125c
set WIRE_LOAD_MODEL    ForQA                   ;# library default model, see README
set WIRE_LOAD_MODE     top                     ;# every net uses the top-level model
set CLK_UNCERTAINTY_NS 0.05                    ;# setup margin for jitter and pre-CTS skew
set CLK_TRANSITION_NS  0.05                    ;# slew assumed at register clock pins
set IO_DELAY_FRACTION  0.20                    ;# input and output delay = 20 % of the period
set DRIVING_CELL       NBUFFX2_RVT             ;# what drives every data input
set LOAD_CELL_PIN      DFFX1_RVT/D             ;# output load = OUTPUT_FANOUT x this pin
set OUTPUT_FANOUT      4
set UNIT_NAND2         NAND2X0_RVT             ;# area unit of the NAND2-equivalent gate count

set lib_db_dir [file join $::env(SAED32_ROOT) lib stdcell_rvt db_nldm]
file mkdir $OUT_DIR
set rpt_dir [file join $OUT_DIR reports]
file mkdir $rpt_dir

# One library for everything: target and link library are the same slow-corner
# .db; DesignWare Foundation supplies the arithmetic (multiplier and adder)
# implementations, built from the same standard cells.  No memory compiler or
# SRAM/ROM macro library is linked, so the sine ROM can only become logic.
set_app_var search_path       [concat [list . $lib_db_dir] $search_path]
set_app_var target_library    [list ${LIB_NAME}.db]
set_app_var synthetic_library [list dw_foundation.sldb]
set_app_var link_library      [concat [list *] $target_library $synthetic_library]

# Warn when an always block would need a latch (none is intended anywhere).
set_app_var hdlin_check_no_latch true
# The wire-load model is fixed below; area-based automatic selection would hand
# differently sized designs different wire models.
set_app_var auto_wire_load_selection false

# Analyse the target library (its alib) now, before anything is compiled,
# into a directory of this run that holds no earlier analysis.  Left to
# compile_ultra, the analysis starts at compile and races the compile
# itself: a compile that gets there first finds only a placeholder alib
# (OPT-1311), analyses the library on the spot and stores a different alib,
# and a netlist mapped with that alib differs (lut256: 17,569.23 against
# 17,568.47 um^2 from identical inputs).  Analysed here, every run maps with
# the same complete alib.
set alib_dir [file join $OUT_DIR alib]
file delete -force $alib_dir
set_app_var alib_library_analysis_path $alib_dir
must alib_analyze_libs

define_design_lib WORK -path ./WORK

# ---------------------------------------------------------------------------
# Read and elaborate the RTL in the compile order of rtl/files.f.
# ---------------------------------------------------------------------------
set file_list_path [file join $RTL_ROOT rtl files.f]
set fh [open $file_list_path r]
set rtl_files {}
foreach line [split [read $fh] "\n"] {
    set line [string trim $line]
    if {$line eq "" || [string match "#*" $line] || [string match "//*" $line]} { continue }
    lappend rtl_files [file join $RTL_ROOT $line]
}
close $fh

must analyze -format sverilog $rtl_files
must elaborate park_core -parameters "ARCH=$ARCH,LUT_BITS=$LUT_BITS,N_ITER=$N_ITER,UNROLL=$UNROLL,HOLD_COEF=$HOLD_COEF"

# The elaborated design carries its parameter values in its name; rename it so
# the netlist top module is exactly park_core and a gate-level testbench can
# instantiate it without parameters.
set elaborated [get_object_name [current_design]]
if {$elaborated ne "park_core"} {
    rename_design $elaborated park_core
}
current_design park_core
must link

redirect [file join $rpt_dir check_design.rpt] { check_design }

# Every register bit as elaboration inferred it, by name, before anything is
# optimised (a read-only query): the flip-flop check follows each bit from
# here to the mapped netlist (registers.rpt) or to the message that removed it.
proc write_elaborated_registers {path} {
    set fh [open $path w]
    puts $fh "# register bits inferred at elaboration (hierarchical name, cell)"
    foreach_in_collection c [sort_collection [all_registers] full_name] {
        puts $fh "[get_object_name $c] [get_attribute -quiet $c ref_name]"
    }
    close $fh
}
must write_elaborated_registers [file join $rpt_dir registers_elab.rpt]

# ---------------------------------------------------------------------------
# Constraints: one clock, I/O delays proportional to the period.
# ---------------------------------------------------------------------------
set_operating_conditions -library $LIB_NAME $OPERATING_COND
set_wire_load_mode $WIRE_LOAD_MODE
set_wire_load_model -name $WIRE_LOAD_MODEL -library $LIB_NAME

set clk_port    [get_ports clk]
set data_inputs [remove_from_collection [all_inputs] $clk_port]
set io_delay_ns [expr {$IO_DELAY_FRACTION * $PERIOD_NS}]
set output_load [expr {$OUTPUT_FANOUT * [load_of ${LIB_NAME}/${LOAD_CELL_PIN}]}]

create_clock -name clk -period $PERIOD_NS $clk_port
set_clock_uncertainty -setup $CLK_UNCERTAINTY_NS [get_clocks clk]
set_clock_transition $CLK_TRANSITION_NS [get_clocks clk]
set_input_delay  $io_delay_ns -clock clk $data_inputs
set_output_delay $io_delay_ns -clock clk [all_outputs]
# The ports inherit the driving cell's design rules (max transition and
# capacitance); that is intended, so the per-port notice UID-401 is muted.
suppress_message UID-401
set_driving_cell -library $LIB_NAME -lib_cell $DRIVING_CELL $data_inputs
set_load $output_load [all_outputs]
if {!$CONSTRAIN_INPUTS} {
    # Ablation only (see CONSTRAIN_INPUTS above); never set in the campaigns
    # whose numbers are compared with each other.
    set_false_path -from $data_inputs
}

redirect [file join $rpt_dir check_timing.rpt] { check_timing }

# ---------------------------------------------------------------------------
# Compile.  compile_ultra with its default datapath extraction maps the four
# multipliers and the adders onto DesignWare standard-cell architectures (an
# ASIC has no hard DSP blocks).  Deliberately absent: -retime (registers stay
# where the RTL puts them, so the measured latency is the RTL latency),
# -gate_clock (no clock-gating cells), -scan (no scan flip-flops).
# -no_autoungroup keeps park_core / u_trig / u_rom_a / u_rom_b / u_dp as
# separate instances so area can be reported per block.  Boundary
# optimisation stays on, so constants (e.g. the always-zero MSB of the first
# ROM address) propagate into sub-blocks.  DC's default leakage optimisation
# (goal max_leakage_power 0, message PWR-850) also stays on: the last compile
# phase resizes cells towards lower leakage without giving up met timing.
# ---------------------------------------------------------------------------
set compile_start [clock seconds]
must compile_ultra -no_autoungroup
set compile_seconds [expr {[clock seconds] - $compile_start}]

change_names -rules verilog -hierarchy

# ---------------------------------------------------------------------------
# Reports (hierarchical design).
# ---------------------------------------------------------------------------
redirect [file join $rpt_dir design.rpt]      { report_design -nosplit }
redirect [file join $rpt_dir area.rpt]        { report_area -nosplit }
redirect [file join $rpt_dir area_hier.rpt]   { report_area -hierarchy -nosplit }
redirect [file join $rpt_dir reference_hier.rpt] { report_reference -hierarchy -nosplit }
redirect [file join $rpt_dir qor.rpt]         { report_qor -nosplit }
redirect [file join $rpt_dir timing.rpt] {
    report_timing -delay_type max -max_paths 10 -nworst 1 -input_pins \
        -transition_time -capacitance -significant_digits 3 -nosplit
}
# Worst path per block, for reading only (path groups are not changed, so the
# optimisation is the same as without this report): which block limits the
# clock, and how much slack the trigonometric engine has of its own.  The
# rotator cores (ARCH 3, 4) have neither engine nor datapath registers (u_dp
# idles and is removed), so a block without registers is reported empty.
redirect [file join $rpt_dir timing_blocks.rpt] {
    foreach {block pattern} {trig_engine "*u_trig/*" datapath "u_dp/*" rotator "*u_rot/*"} {
        puts "BLOCK $block: worst setup path ending at a register inside the block"
        set endpoints [filter_collection [all_registers -data_pins] "full_name =~ $pattern"]
        if {[sizeof_collection $endpoints] == 0} { puts "(no registers)"; continue }
        report_timing -to $endpoints -delay_type max -max_paths 1 -significant_digits 3 -nosplit
    }
    puts "BLOCK outputs: worst setup path ending at an output port"
    report_timing -to [all_outputs] -delay_type max -max_paths 1 -significant_digits 3 -nosplit
}
# Register-to-register and input-to-register worst paths, apart: a rotator
# scales its inputs before R0, so its clock can be set by the input delay
# assumption rather than by its own stages (docs/DESIGN.md section 9.2).
redirect [file join $rpt_dir timing_reg2reg.rpt] {
    report_timing -from [all_registers -clock_pins] -to [all_registers -data_pins] \
        -delay_type max -max_paths 1 -significant_digits 3 -nosplit
}
redirect [file join $rpt_dir timing_in2reg.rpt] {
    report_timing -from $data_inputs -to [all_registers -data_pins] \
        -delay_type max -max_paths 1 -significant_digits 3 -nosplit
}
# The other two path classes, so that the four together cover every
# constrained path: the worst slack of the design is the smallest of the four.
redirect [file join $rpt_dir timing_reg2out.rpt] {
    report_timing -from [all_registers -clock_pins] -to [all_outputs] \
        -delay_type max -max_paths 1 -significant_digits 3 -nosplit
}
redirect [file join $rpt_dir timing_in2out.rpt] {
    report_timing -from $data_inputs -to [all_outputs] \
        -delay_type max -max_paths 1 -significant_digits 3 -nosplit
}
redirect [file join $rpt_dir constraints.rpt] { report_constraint -all_violators -nosplit -significant_digits 3 }
redirect [file join $rpt_dir resources.rpt]   { report_resources -hierarchy -nosplit }
redirect [file join $rpt_dir power.rpt] {
    puts "ESTIMATE, NOT A MEASUREMENT: vectorless power from DC default switching"
    puts "activity (primary inputs: toggle rate power_default_toggle_rate per clock,"
    puts "static probability power_default_static_probability; propagated through"
    puts "the logic), wire-load capacitance, no SAIF/VCD, no clock tree."
    puts "power_default_toggle_rate        = [get_app_var power_default_toggle_rate]"
    puts "power_default_static_probability = [get_app_var power_default_static_probability]"
    report_power -nosplit
}

# Leaf-cell count, flip-flop count and cell area below every hierarchical
# instance, so the per-block numbers can be checked against report_area.
# Constant drivers (**logic_0** / **logic_1**) are not library cells and have
# no area; they are left out, as report_area does.
proc write_instance_summary {path} {
    set fh [open $path w]
    puts $fh "# instance  design  leaf_cells  sequential_cells  cell_area_um2"
    puts $fh "# '.' is the whole design; every other row includes all levels below the instance."
    set rows [list [list . [get_object_name [current_design]]]]
    foreach_in_collection inst [get_cells -hierarchical -filter "is_hierarchical==true"] {
        lappend rows [list [get_object_name $inst] [get_attribute $inst ref_name]]
    }
    foreach row $rows {
        lassign $row inst design
        if {$inst ne "."} { current_instance $inst }
        set cells 0
        set seq 0
        set area 0.0
        foreach_in_collection c [get_cells -hierarchical -filter "is_hierarchical==false"] {
            set cell_area [get_attribute -quiet $c area]
            if {$cell_area eq ""} { continue }
            incr cells
            if {[get_attribute $c is_sequential] eq "true"} { incr seq }
            set area [expr {$area + $cell_area}]
        }
        puts $fh [format "%s %s %d %d %.6f" $inst $design $cells $seq $area]
        current_instance
    }
    close $fh
}
must write_instance_summary [file join $rpt_dir instances.rpt]

if {$WRITE_NETLIST} {
    # Write every cell pin, unconnected ones included, so a simulator does not
    # warn about missing port connections on the cells' unused outputs.
    set_app_var verilogout_no_tri true
    set_app_var verilogout_show_unconnected_pins true
    must write -format verilog -hierarchy -output [file join $OUT_DIR park_core.v]
    must write_sdf -version 2.1 [file join $OUT_DIR park_core.sdf]
    must write_sdc [file join $OUT_DIR park_core.sdc]
}

# ---------------------------------------------------------------------------
# Flat view: the same netlist with the hierarchy dissolved, for per-cell-type
# totals across the whole core (report_reference) and the flat area summary.
# ---------------------------------------------------------------------------
must ungroup -all -flatten
redirect [file join $rpt_dir area_flat.rpt]      { report_area -nosplit }
redirect [file join $rpt_dir reference_flat.rpt] { report_reference -nosplit }

# Every flip-flop of the mapped netlist with its library cell, whether its own
# output reaches its data input through logic only (feedback=1: a register
# that can hold its value, built as a multiplexer in front of an ordinary
# flip-flop rather than as an enable flip-flop) and, per input pin other than
# the clock, the library cell (or port, or constant) driving it: which
# registers survive mapping (the flip-flop check compares the names with
# registers_elab.rpt), and how a register that holds its value is built.
proc write_register_inventory {path} {
    set fh [open $path w]
    puts $fh "# register  lib_cell  feedback=0|1  pin=driver_lib_cell(driver_pin) ..."
    set regs [get_cells -hierarchical -filter "is_hierarchical==false && is_sequential==true"]
    foreach_in_collection c [sort_collection $regs full_name] {
        set data_pins [get_pins -of_objects $c -filter "pin_direction==in && is_clock_pin!=true"]
        set sources [all_fanin -to $data_pins -flat -startpoints_only -only_cells]
        set feedback [expr {[sizeof_collection [remove_from_collection $sources [remove_from_collection $sources $c]]] > 0}]
        set fields [list [get_object_name $c] [get_attribute $c ref_name] "feedback=$feedback"]
        foreach_in_collection p [get_pins -of_objects $c -filter "pin_direction==in"] {
            set pin [lindex [split [get_object_name $p] /] end]
            if {[get_attribute -quiet $p is_clock_pin] eq "true"} { continue }
            set net [get_nets -quiet -of_objects $p]
            set what "unconnected"
            if {[sizeof_collection $net] > 0} {
                set drv [get_pins -quiet -leaf -of_objects $net -filter "pin_direction==out"]
                set port [get_ports -quiet -of_objects $net]
                if {[sizeof_collection $drv] > 0} {
                    set d [index_collection $drv 0]
                    set dcell [get_cells -of_objects $d]
                    set what "[get_attribute $dcell ref_name]([lindex [split [get_object_name $d] /] end])"
                } elseif {[sizeof_collection $port] > 0} {
                    set what "port([get_object_name [index_collection $port 0]])"
                } else {
                    set what "[get_object_name $net]"
                }
            }
            lappend fields "$pin=$what"
        }
        puts $fh [join $fields " "]
    }
    close $fh
}
must write_register_inventory [file join $rpt_dir registers.rpt]

# Combinational cells by the registers they feed or the pins they hang from,
# so that blocks the hierarchy does not separate get an area of their own:
#   dp_products  the cone of u_dp's product registers, cells inside u_dp
#                only: the four 16 x 18 multipliers (and the buffering of
#                their operands inside u_dp)
#   dp_products_fanin  the same cone without that restriction: it also holds
#                the buffers on the coefficient register's outputs inside the
#                engine (u_trig) that drive the multipliers' operands
#   dp_sums      the cone of u_dp's u/v registers: sums, rounding, saturation
#   in_xy        everything between the x, y pins and the first registers:
#                for the rotators the gain-compensation constant multipliers,
#                their rounding and the quarter turn of pre
#   in_theta     the same from the theta pins (z0 and quadrant, or the ROMs)
#   rotation     the cone of the rotation registers (CORDIC and rotator
#                engines): the micro-rotation chain, its shifters and the
#                load multiplexers
#   post         the cone of the register after the rotation: post-rotation
#                and, where it holds, its recirculating multiplexers
# Cones may overlap (a cell in two cones is counted in both); a cone without
# registers or pins in this design is reported as 0 cells.
proc cone_cells {kind objects {within ""}} {
    if {[sizeof_collection $objects] == 0} { return {} }
    if {$kind eq "fanin"} {
        set cells [all_fanin -to $objects -flat -only_cells]
    } else {
        set cells [all_fanout -from $objects -flat -only_cells]
    }
    set cells [filter_collection $cells "is_sequential!=true"]
    # all_fanin -flat crosses instance boundaries; "within" keeps the cells of
    # one instance (full name prefix), e.g. u_dp/ for the multipliers.
    if {$within ne ""} { set cells [filter_collection $cells "full_name=~${within}*"] }
    return $cells
}
proc data_pins_of {pattern} {
    set regs [get_cells -quiet -hierarchical -filter "is_sequential==true && full_name=~$pattern"]
    if {[sizeof_collection $regs] == 0} { return {} }
    return [get_pins -of_objects $regs -filter "pin_direction==in && is_clock_pin!=true"]
}
proc write_cones {path} {
    set fh [open $path w]
    puts $fh "# cone  combinational_cells  area_um2"
    # label  fanin|fanout  objects  instance the cells must lie in ("" = any)
    set specs [list \
        dp_products fanin [data_pins_of "u_dp/p_*_reg*"] u_dp/ \
        dp_products_fanin fanin [data_pins_of "u_dp/p_*_reg*"] "" \
        dp_sums     fanin [add_to_collection [data_pins_of "u_dp/u_reg*"] [data_pins_of "u_dp/v_reg*"]] "" \
        in_xy       fanout [get_ports -quiet {x[*] y[*]}] "" \
        in_theta    fanout [get_ports -quiet {theta[*]}] "" \
        rotation    fanin [data_pins_of "*u_*/rot*_reg*"] "" \
        post        fanin [add_to_collection [add_to_collection [data_pins_of "*u_trig/out_cos_reg*"] \
                              [data_pins_of "*u_trig/out_sin_reg*"]] \
                              [add_to_collection [data_pins_of "*u_rot/u_reg*"] [data_pins_of "*u_rot/v_reg*"]]] ""]
    foreach {label kind objects within} $specs {
        set n 0
        set area 0.0
        foreach_in_collection c [cone_cells $kind $objects $within] {
            set a [get_attribute -quiet $c area]
            if {$a eq ""} { continue }
            incr n
            set area [expr {$area + $a}]
        }
        puts $fh [format "%s %d %.6f" $label $n $area]
    }
    close $fh
}
must write_cones [file join $rpt_dir cones.rpt]

# ---------------------------------------------------------------------------
# Run record: settings and versions the parser copies into the CSV.
# ---------------------------------------------------------------------------
set fh [open [file join $OUT_DIR run_info.txt] w]
puts $fh "config=$CONFIG"
puts $fh "arch=$ARCH"
puts $fh "lut_bits=$LUT_BITS"
puts $fh "n_iter=$N_ITER"
puts $fh "unroll=$UNROLL"
puts $fh "hold_coef=$HOLD_COEF"
puts $fh "constrain_inputs=$CONSTRAIN_INPUTS"
puts $fh "period_ns=$PERIOD_NS"
puts $fh "dc_version=$sh_product_version"
puts $fh "library=$LIB_NAME"
puts $fh "operating_conditions=$OPERATING_COND"
puts $fh "wire_load_model=$WIRE_LOAD_MODEL"
puts $fh "wire_load_mode=$WIRE_LOAD_MODE"
puts $fh "clock_uncertainty_ns=$CLK_UNCERTAINTY_NS"
puts $fh "clock_transition_ns=$CLK_TRANSITION_NS"
puts $fh "io_delay_fraction=$IO_DELAY_FRACTION"
puts $fh "io_delay_ns=$io_delay_ns"
puts $fh "driving_cell=$DRIVING_CELL"
puts $fh "output_load_ff=$output_load"
puts $fh "unit_nand2=$UNIT_NAND2"
puts $fh "unit_nand2_area_um2=[get_attribute [get_lib_cells ${LIB_NAME}/${UNIT_NAND2}] area]"
puts $fh "compile_seconds=$compile_seconds"
puts $fh "dc_seconds=[expr {[clock seconds] - $run_start}]"
puts $fh "status=done"
close $fh

exit 0
