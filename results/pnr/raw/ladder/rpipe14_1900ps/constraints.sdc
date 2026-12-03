# Written by pnr/run_pnr.py: the SDC of syn/rpipe14_1900ps (synthesised at 1.9 ns) with the clock period
# set to 1.9 ns and the 85 input/output delays to 0.2 x 1.9 ns; nothing else changed.
###################################################################

# Created by write_sdc on Thu Dec  3 11:55:34 2026

###################################################################
set sdc_version 2.1

set_units -time ns -resistance MOhm -capacitance fF -voltage V -current uA
set_operating_conditions ss0p95v125c -library saed32rvt_ss0p95v125c
set_wire_load_mode top
set_wire_load_model -name ForQA -library saed32rvt_ss0p95v125c
set_driving_cell -lib_cell NBUFFX2_RVT -library saed32rvt_ss0p95v125c          \
[get_ports rst]
set_driving_cell -lib_cell NBUFFX2_RVT -library saed32rvt_ss0p95v125c          \
[get_ports in_valid]
set_driving_cell -lib_cell NBUFFX2_RVT -library saed32rvt_ss0p95v125c          \
[get_ports mode]
set_driving_cell -lib_cell NBUFFX2_RVT -library saed32rvt_ss0p95v125c          \
[get_ports {theta[15]}]
set_driving_cell -lib_cell NBUFFX2_RVT -library saed32rvt_ss0p95v125c          \
[get_ports {theta[14]}]
set_driving_cell -lib_cell NBUFFX2_RVT -library saed32rvt_ss0p95v125c          \
[get_ports {theta[13]}]
set_driving_cell -lib_cell NBUFFX2_RVT -library saed32rvt_ss0p95v125c          \
[get_ports {theta[12]}]
set_driving_cell -lib_cell NBUFFX2_RVT -library saed32rvt_ss0p95v125c          \
[get_ports {theta[11]}]
set_driving_cell -lib_cell NBUFFX2_RVT -library saed32rvt_ss0p95v125c          \
[get_ports {theta[10]}]
set_driving_cell -lib_cell NBUFFX2_RVT -library saed32rvt_ss0p95v125c          \
[get_ports {theta[9]}]
set_driving_cell -lib_cell NBUFFX2_RVT -library saed32rvt_ss0p95v125c          \
[get_ports {theta[8]}]
set_driving_cell -lib_cell NBUFFX2_RVT -library saed32rvt_ss0p95v125c          \
[get_ports {theta[7]}]
set_driving_cell -lib_cell NBUFFX2_RVT -library saed32rvt_ss0p95v125c          \
[get_ports {theta[6]}]
set_driving_cell -lib_cell NBUFFX2_RVT -library saed32rvt_ss0p95v125c          \
[get_ports {theta[5]}]
set_driving_cell -lib_cell NBUFFX2_RVT -library saed32rvt_ss0p95v125c          \
[get_ports {theta[4]}]
set_driving_cell -lib_cell NBUFFX2_RVT -library saed32rvt_ss0p95v125c          \
[get_ports {theta[3]}]
set_driving_cell -lib_cell NBUFFX2_RVT -library saed32rvt_ss0p95v125c          \
[get_ports {theta[2]}]
set_driving_cell -lib_cell NBUFFX2_RVT -library saed32rvt_ss0p95v125c          \
[get_ports {theta[1]}]
set_driving_cell -lib_cell NBUFFX2_RVT -library saed32rvt_ss0p95v125c          \
[get_ports {theta[0]}]
set_driving_cell -lib_cell NBUFFX2_RVT -library saed32rvt_ss0p95v125c          \
[get_ports {x[15]}]
set_driving_cell -lib_cell NBUFFX2_RVT -library saed32rvt_ss0p95v125c          \
[get_ports {x[14]}]
set_driving_cell -lib_cell NBUFFX2_RVT -library saed32rvt_ss0p95v125c          \
[get_ports {x[13]}]
set_driving_cell -lib_cell NBUFFX2_RVT -library saed32rvt_ss0p95v125c          \
[get_ports {x[12]}]
set_driving_cell -lib_cell NBUFFX2_RVT -library saed32rvt_ss0p95v125c          \
[get_ports {x[11]}]
set_driving_cell -lib_cell NBUFFX2_RVT -library saed32rvt_ss0p95v125c          \
[get_ports {x[10]}]
set_driving_cell -lib_cell NBUFFX2_RVT -library saed32rvt_ss0p95v125c          \
[get_ports {x[9]}]
set_driving_cell -lib_cell NBUFFX2_RVT -library saed32rvt_ss0p95v125c          \
[get_ports {x[8]}]
set_driving_cell -lib_cell NBUFFX2_RVT -library saed32rvt_ss0p95v125c          \
[get_ports {x[7]}]
set_driving_cell -lib_cell NBUFFX2_RVT -library saed32rvt_ss0p95v125c          \
[get_ports {x[6]}]
set_driving_cell -lib_cell NBUFFX2_RVT -library saed32rvt_ss0p95v125c          \
[get_ports {x[5]}]
set_driving_cell -lib_cell NBUFFX2_RVT -library saed32rvt_ss0p95v125c          \
[get_ports {x[4]}]
set_driving_cell -lib_cell NBUFFX2_RVT -library saed32rvt_ss0p95v125c          \
[get_ports {x[3]}]
set_driving_cell -lib_cell NBUFFX2_RVT -library saed32rvt_ss0p95v125c          \
[get_ports {x[2]}]
set_driving_cell -lib_cell NBUFFX2_RVT -library saed32rvt_ss0p95v125c          \
[get_ports {x[1]}]
set_driving_cell -lib_cell NBUFFX2_RVT -library saed32rvt_ss0p95v125c          \
[get_ports {x[0]}]
set_driving_cell -lib_cell NBUFFX2_RVT -library saed32rvt_ss0p95v125c          \
[get_ports {y[15]}]
set_driving_cell -lib_cell NBUFFX2_RVT -library saed32rvt_ss0p95v125c          \
[get_ports {y[14]}]
set_driving_cell -lib_cell NBUFFX2_RVT -library saed32rvt_ss0p95v125c          \
[get_ports {y[13]}]
set_driving_cell -lib_cell NBUFFX2_RVT -library saed32rvt_ss0p95v125c          \
[get_ports {y[12]}]
set_driving_cell -lib_cell NBUFFX2_RVT -library saed32rvt_ss0p95v125c          \
[get_ports {y[11]}]
set_driving_cell -lib_cell NBUFFX2_RVT -library saed32rvt_ss0p95v125c          \
[get_ports {y[10]}]
set_driving_cell -lib_cell NBUFFX2_RVT -library saed32rvt_ss0p95v125c          \
[get_ports {y[9]}]
set_driving_cell -lib_cell NBUFFX2_RVT -library saed32rvt_ss0p95v125c          \
[get_ports {y[8]}]
set_driving_cell -lib_cell NBUFFX2_RVT -library saed32rvt_ss0p95v125c          \
[get_ports {y[7]}]
set_driving_cell -lib_cell NBUFFX2_RVT -library saed32rvt_ss0p95v125c          \
[get_ports {y[6]}]
set_driving_cell -lib_cell NBUFFX2_RVT -library saed32rvt_ss0p95v125c          \
[get_ports {y[5]}]
set_driving_cell -lib_cell NBUFFX2_RVT -library saed32rvt_ss0p95v125c          \
[get_ports {y[4]}]
set_driving_cell -lib_cell NBUFFX2_RVT -library saed32rvt_ss0p95v125c          \
[get_ports {y[3]}]
set_driving_cell -lib_cell NBUFFX2_RVT -library saed32rvt_ss0p95v125c          \
[get_ports {y[2]}]
set_driving_cell -lib_cell NBUFFX2_RVT -library saed32rvt_ss0p95v125c          \
[get_ports {y[1]}]
set_driving_cell -lib_cell NBUFFX2_RVT -library saed32rvt_ss0p95v125c          \
[get_ports {y[0]}]
set_load -pin_load 1.98158 [get_ports in_ready]
set_load -pin_load 1.98158 [get_ports out_valid]
set_load -pin_load 1.98158 [get_ports {u[15]}]
set_load -pin_load 1.98158 [get_ports {u[14]}]
set_load -pin_load 1.98158 [get_ports {u[13]}]
set_load -pin_load 1.98158 [get_ports {u[12]}]
set_load -pin_load 1.98158 [get_ports {u[11]}]
set_load -pin_load 1.98158 [get_ports {u[10]}]
set_load -pin_load 1.98158 [get_ports {u[9]}]
set_load -pin_load 1.98158 [get_ports {u[8]}]
set_load -pin_load 1.98158 [get_ports {u[7]}]
set_load -pin_load 1.98158 [get_ports {u[6]}]
set_load -pin_load 1.98158 [get_ports {u[5]}]
set_load -pin_load 1.98158 [get_ports {u[4]}]
set_load -pin_load 1.98158 [get_ports {u[3]}]
set_load -pin_load 1.98158 [get_ports {u[2]}]
set_load -pin_load 1.98158 [get_ports {u[1]}]
set_load -pin_load 1.98158 [get_ports {u[0]}]
set_load -pin_load 1.98158 [get_ports {v[15]}]
set_load -pin_load 1.98158 [get_ports {v[14]}]
set_load -pin_load 1.98158 [get_ports {v[13]}]
set_load -pin_load 1.98158 [get_ports {v[12]}]
set_load -pin_load 1.98158 [get_ports {v[11]}]
set_load -pin_load 1.98158 [get_ports {v[10]}]
set_load -pin_load 1.98158 [get_ports {v[9]}]
set_load -pin_load 1.98158 [get_ports {v[8]}]
set_load -pin_load 1.98158 [get_ports {v[7]}]
set_load -pin_load 1.98158 [get_ports {v[6]}]
set_load -pin_load 1.98158 [get_ports {v[5]}]
set_load -pin_load 1.98158 [get_ports {v[4]}]
set_load -pin_load 1.98158 [get_ports {v[3]}]
set_load -pin_load 1.98158 [get_ports {v[2]}]
set_load -pin_load 1.98158 [get_ports {v[1]}]
set_load -pin_load 1.98158 [get_ports {v[0]}]
create_clock [get_ports clk]  -period 1.9  -waveform {0 0.95}
set_clock_uncertainty -setup 0.05  [get_clocks clk]
set_clock_transition -max -rise 0.05 [get_clocks clk]
set_clock_transition -max -fall 0.05 [get_clocks clk]
set_clock_transition -min -rise 0.05 [get_clocks clk]
set_clock_transition -min -fall 0.05 [get_clocks clk]
set_input_delay -clock clk  0.38  [get_ports rst]
set_input_delay -clock clk  0.38  [get_ports in_valid]
set_input_delay -clock clk  0.38  [get_ports mode]
set_input_delay -clock clk  0.38  [get_ports {theta[15]}]
set_input_delay -clock clk  0.38  [get_ports {theta[14]}]
set_input_delay -clock clk  0.38  [get_ports {theta[13]}]
set_input_delay -clock clk  0.38  [get_ports {theta[12]}]
set_input_delay -clock clk  0.38  [get_ports {theta[11]}]
set_input_delay -clock clk  0.38  [get_ports {theta[10]}]
set_input_delay -clock clk  0.38  [get_ports {theta[9]}]
set_input_delay -clock clk  0.38  [get_ports {theta[8]}]
set_input_delay -clock clk  0.38  [get_ports {theta[7]}]
set_input_delay -clock clk  0.38  [get_ports {theta[6]}]
set_input_delay -clock clk  0.38  [get_ports {theta[5]}]
set_input_delay -clock clk  0.38  [get_ports {theta[4]}]
set_input_delay -clock clk  0.38  [get_ports {theta[3]}]
set_input_delay -clock clk  0.38  [get_ports {theta[2]}]
set_input_delay -clock clk  0.38  [get_ports {theta[1]}]
set_input_delay -clock clk  0.38  [get_ports {theta[0]}]
set_input_delay -clock clk  0.38  [get_ports {x[15]}]
set_input_delay -clock clk  0.38  [get_ports {x[14]}]
set_input_delay -clock clk  0.38  [get_ports {x[13]}]
set_input_delay -clock clk  0.38  [get_ports {x[12]}]
set_input_delay -clock clk  0.38  [get_ports {x[11]}]
set_input_delay -clock clk  0.38  [get_ports {x[10]}]
set_input_delay -clock clk  0.38  [get_ports {x[9]}]
set_input_delay -clock clk  0.38  [get_ports {x[8]}]
set_input_delay -clock clk  0.38  [get_ports {x[7]}]
set_input_delay -clock clk  0.38  [get_ports {x[6]}]
set_input_delay -clock clk  0.38  [get_ports {x[5]}]
set_input_delay -clock clk  0.38  [get_ports {x[4]}]
set_input_delay -clock clk  0.38  [get_ports {x[3]}]
set_input_delay -clock clk  0.38  [get_ports {x[2]}]
set_input_delay -clock clk  0.38  [get_ports {x[1]}]
set_input_delay -clock clk  0.38  [get_ports {x[0]}]
set_input_delay -clock clk  0.38  [get_ports {y[15]}]
set_input_delay -clock clk  0.38  [get_ports {y[14]}]
set_input_delay -clock clk  0.38  [get_ports {y[13]}]
set_input_delay -clock clk  0.38  [get_ports {y[12]}]
set_input_delay -clock clk  0.38  [get_ports {y[11]}]
set_input_delay -clock clk  0.38  [get_ports {y[10]}]
set_input_delay -clock clk  0.38  [get_ports {y[9]}]
set_input_delay -clock clk  0.38  [get_ports {y[8]}]
set_input_delay -clock clk  0.38  [get_ports {y[7]}]
set_input_delay -clock clk  0.38  [get_ports {y[6]}]
set_input_delay -clock clk  0.38  [get_ports {y[5]}]
set_input_delay -clock clk  0.38  [get_ports {y[4]}]
set_input_delay -clock clk  0.38  [get_ports {y[3]}]
set_input_delay -clock clk  0.38  [get_ports {y[2]}]
set_input_delay -clock clk  0.38  [get_ports {y[1]}]
set_input_delay -clock clk  0.38  [get_ports {y[0]}]
set_output_delay -clock clk  0.38  [get_ports in_ready]
set_output_delay -clock clk  0.38  [get_ports out_valid]
set_output_delay -clock clk  0.38  [get_ports {u[15]}]
set_output_delay -clock clk  0.38  [get_ports {u[14]}]
set_output_delay -clock clk  0.38  [get_ports {u[13]}]
set_output_delay -clock clk  0.38  [get_ports {u[12]}]
set_output_delay -clock clk  0.38  [get_ports {u[11]}]
set_output_delay -clock clk  0.38  [get_ports {u[10]}]
set_output_delay -clock clk  0.38  [get_ports {u[9]}]
set_output_delay -clock clk  0.38  [get_ports {u[8]}]
set_output_delay -clock clk  0.38  [get_ports {u[7]}]
set_output_delay -clock clk  0.38  [get_ports {u[6]}]
set_output_delay -clock clk  0.38  [get_ports {u[5]}]
set_output_delay -clock clk  0.38  [get_ports {u[4]}]
set_output_delay -clock clk  0.38  [get_ports {u[3]}]
set_output_delay -clock clk  0.38  [get_ports {u[2]}]
set_output_delay -clock clk  0.38  [get_ports {u[1]}]
set_output_delay -clock clk  0.38  [get_ports {u[0]}]
set_output_delay -clock clk  0.38  [get_ports {v[15]}]
set_output_delay -clock clk  0.38  [get_ports {v[14]}]
set_output_delay -clock clk  0.38  [get_ports {v[13]}]
set_output_delay -clock clk  0.38  [get_ports {v[12]}]
set_output_delay -clock clk  0.38  [get_ports {v[11]}]
set_output_delay -clock clk  0.38  [get_ports {v[10]}]
set_output_delay -clock clk  0.38  [get_ports {v[9]}]
set_output_delay -clock clk  0.38  [get_ports {v[8]}]
set_output_delay -clock clk  0.38  [get_ports {v[7]}]
set_output_delay -clock clk  0.38  [get_ports {v[6]}]
set_output_delay -clock clk  0.38  [get_ports {v[5]}]
set_output_delay -clock clk  0.38  [get_ports {v[4]}]
set_output_delay -clock clk  0.38  [get_ports {v[3]}]
set_output_delay -clock clk  0.38  [get_ports {v[2]}]
set_output_delay -clock clk  0.38  [get_ports {v[1]}]
set_output_delay -clock clk  0.38  [get_ports {v[0]}]
