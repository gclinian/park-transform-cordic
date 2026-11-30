`default_nettype none
// park_core -- fixed-point forward / inverse Park transform (docs/DESIGN.md
// section 4).  One trigonometric engine, chosen by ARCH at elaboration, feeds
// the common vector datapath; mode selects the direction per transaction.
// ARCH 3 and 4 (section 9.2) rotate the input vector directly instead: no
// trig engine, and the datapath instance idles with constant inputs.
//
// Latency, with C = ceil(N_ITER / UNROLL) rotation cycles (C = N_ITER at the
// default UNROLL = 1):
//   ARCH 0  trig_lut            2     + 2 = 4         II 1
//   ARCH 1  trig_cordic_folded  C+2   + 2 = C+4       II C+1
//   ARCH 2  trig_cordic_pipe    C+2   + 2 = C+4       II 1
//   ARCH 3  park_rot_folded     C+2                   II C+1
//   ARCH 4  park_rot_pipe       C+2                   II 1
//
//   in_valid, mode, theta, x, y -> u_trig -> valid, cos, sin, mode, x, y -> u_dp -> out_valid, u, v
//   in_valid, mode, theta, x, y -> u_rot  -> out_valid, u, v       (ARCH 3, 4; u_dp idles)
//   in_ready <- u_trig or u_rot
//
// HOLD_COEF (docs/DESIGN.md 3.5, 9.2) only matters to the folded cores: it
// makes the register after the rotation (trig_cordic_folded's coefficient
// register, park_rot_folded's output register) load only with a result.  It
// changes no output value and no cycle; 0 keeps the every-edge loading for
// comparison.
//
// Only the selected engine is elaborated.  An unsupported parameter value
// (ARCH outside 0..4, LUT_BITS outside 6..10, N_ITER outside 1..NMAX, UNROLL
// outside 1..N_ITER) instantiates a module that does not exist, whose name
// states the violated constraint: VCS and Xcelium stop at elaboration; Design
// Compiler elaborates a black box and stops at link (syn/dc_synth.tcl requires
// link to succeed).
module park_core
    import park_pkg::*;
#(
    parameter int ARCH      = 0,    // 0 LUT, 1 folded CORDIC, 2 pipelined CORDIC,
                                    // 3 folded rotator, 4 pipelined rotator
    parameter int LUT_BITS  = 8,    // log2 of quarter-wave intervals (ARCH 0)
    parameter int N_ITER    = 14,   // CORDIC micro-rotations (ARCH 1..4)
    parameter int UNROLL    = 1,    // micro-rotations per clock (ARCH 1..4)
    parameter bit HOLD_COEF = 1'b1  // ARCH 1, 3: the register after the rotation loads
                                    // only with a result (0: on every edge)
) (
    input  wire                 clk,
    input  wire                 rst,       // active-high, synchronous
    input  wire                 in_valid,
    output logic                in_ready,
    input  wire                 mode,      // 0 forward, 1 inverse
    input  wire  [A-1:0]        theta,
    input  wire  signed [W-1:0] x,
    input  wire  signed [W-1:0] y,
    output logic                out_valid,
    output logic signed [W-1:0] u,
    output logic signed [W-1:0] v
);

    // ---- parameter checks --------------------------------------------------
    if (ARCH < 0 || ARCH > 4) begin : g_bad_arch
        park_core_ARCH_must_be_0_to_4 u_unsupported_parameter ();
    end
    if (LUT_BITS < 6 || LUT_BITS > 10) begin : g_bad_lut_bits
        park_core_LUT_BITS_must_be_6_to_10 u_unsupported_parameter ();
    end
    if (N_ITER < 1 || N_ITER > NMAX) begin : g_bad_n_iter
        // The name spells out NMAX = 24 (park_const_pkg); keep the two equal.
        park_core_N_ITER_must_be_1_to_24 u_unsupported_parameter ();
    end
    if (UNROLL < 1 || UNROLL > N_ITER) begin : g_bad_unroll
        park_core_UNROLL_must_be_1_to_N_ITER u_unsupported_parameter ();
    end

    // ---- trigonometric engine ----------------------------------------------
    logic                 trig_valid, trig_mode;
    logic signed [CW-1:0] trig_cos, trig_sin;
    logic signed [W-1:0]  trig_x, trig_y;

    if (ARCH == 0) begin : g_lut
        trig_lut #(.LUT_BITS(LUT_BITS)) u_trig (
            .clk, .rst, .in_valid, .in_ready, .mode, .theta, .x, .y,
            .out_valid(trig_valid), .out_cos(trig_cos), .out_sin(trig_sin),
            .out_mode(trig_mode),   .out_x(trig_x),     .out_y(trig_y)
        );
    end else if (ARCH == 1) begin : g_fold
        trig_cordic_folded #(.N_ITER(N_ITER), .UNROLL(UNROLL), .HOLD_COEF(HOLD_COEF)) u_trig (
            .clk, .rst, .in_valid, .in_ready, .mode, .theta, .x, .y,
            .out_valid(trig_valid), .out_cos(trig_cos), .out_sin(trig_sin),
            .out_mode(trig_mode),   .out_x(trig_x),     .out_y(trig_y)
        );
    end else if (ARCH == 2) begin : g_pipe
        trig_cordic_pipe #(.N_ITER(N_ITER), .UNROLL(UNROLL)) u_trig (
            .clk, .rst, .in_valid, .in_ready, .mode, .theta, .x, .y,
            .out_valid(trig_valid), .out_cos(trig_cos), .out_sin(trig_sin),
            .out_mode(trig_mode),   .out_x(trig_x),     .out_y(trig_y)
        );
    end else begin : g_no_trig     // ARCH 3, 4: no engine, the datapath idles
        assign trig_valid = 1'b0;
        assign trig_mode  = 1'b0;
        assign trig_cos   = '0;
        assign trig_sin   = '0;
        assign trig_x     = '0;
        assign trig_y     = '0;
    end

    // ---- common vector datapath --------------------------------------------
    // Instantiated for every ARCH: an instance inside a generate block would
    // lose the hierarchical path u_dp that the synthesis reports and the
    // waveform checks name.  For ARCH 3 and 4 its inputs are constant and its
    // outputs open, so it idles in simulation and synthesis removes all of it.
    logic                dp_valid;
    logic signed [W-1:0] dp_u, dp_v;

    park_datapath u_dp (
        .clk, .rst,
        .in_valid(trig_valid), .in_mode(trig_mode),
        .in_x(trig_x),         .in_y(trig_y),
        .in_cos(trig_cos),     .in_sin(trig_sin),
        .out_valid(dp_valid),  .u(dp_u), .v(dp_v)
    );

    // ---- outputs: the datapath (ARCH 0..2) or the vector rotator (ARCH 3, 4)
    if (ARCH <= 2) begin : g_dp_out
        assign out_valid = dp_valid;
        assign u         = dp_u;
        assign v         = dp_v;
    end else if (ARCH == 3) begin : g_rfold
        park_rot_folded #(.N_ITER(N_ITER), .UNROLL(UNROLL), .HOLD_OUT(HOLD_COEF)) u_rot (
            .clk, .rst, .in_valid, .in_ready, .mode, .theta, .x, .y,
            .out_valid, .u, .v
        );
    end else if (ARCH == 4) begin : g_rpipe
        park_rot_pipe #(.N_ITER(N_ITER), .UNROLL(UNROLL)) u_rot (
            .clk, .rst, .in_valid, .in_ready, .mode, .theta, .x, .y,
            .out_valid, .u, .v
        );
    end

endmodule : park_core
`default_nettype wire
