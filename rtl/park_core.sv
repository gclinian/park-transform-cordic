`default_nettype none
// park_core -- fixed-point forward / inverse Park transform (docs/DESIGN.md
// section 4).  One trigonometric engine, chosen by ARCH at elaboration, feeds
// the common vector datapath; mode selects the direction per transaction.
//
// Latency = engine stages + 2 datapath stages:
//   ARCH 0  trig_lut            2     + 2 = 4         II 1
//   ARCH 1  trig_cordic_folded  N+2   + 2 = N_ITER+4  II N_ITER+1
//   ARCH 2  trig_cordic_pipe    N+2   + 2 = N_ITER+4  II 1
//
//   in_valid, mode, theta, x, y -> u_trig -> valid, cos, sin, mode, x, y -> u_dp -> out_valid, u, v
//   in_ready <- u_trig
//
// Only the selected engine is elaborated.  An unsupported parameter value
// (ARCH outside 0..2, LUT_BITS outside 6..10, N_ITER outside 1..NMAX)
// instantiates a module that does not exist, whose name states the violated
// constraint: VCS and Xcelium stop at elaboration; Design Compiler elaborates
// a black box and stops at link (syn/dc_synth.tcl requires link to succeed).
module park_core
    import park_pkg::*;
#(
    parameter int ARCH     = 0,   // 0 LUT, 1 folded CORDIC, 2 pipelined CORDIC
    parameter int LUT_BITS = 8,   // log2 of quarter-wave intervals (ARCH 0)
    parameter int N_ITER   = 14   // CORDIC micro-rotations (ARCH 1, 2)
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
    if (ARCH < 0 || ARCH > 2) begin : g_bad_arch
        park_core_ARCH_must_be_0_1_or_2 u_unsupported_parameter ();
    end
    if (LUT_BITS < 6 || LUT_BITS > 10) begin : g_bad_lut_bits
        park_core_LUT_BITS_must_be_6_to_10 u_unsupported_parameter ();
    end
    if (N_ITER < 1 || N_ITER > NMAX) begin : g_bad_n_iter
        // The name spells out NMAX = 24 (park_const_pkg); keep the two equal.
        park_core_N_ITER_must_be_1_to_24 u_unsupported_parameter ();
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
        trig_cordic_folded #(.N_ITER(N_ITER)) u_trig (
            .clk, .rst, .in_valid, .in_ready, .mode, .theta, .x, .y,
            .out_valid(trig_valid), .out_cos(trig_cos), .out_sin(trig_sin),
            .out_mode(trig_mode),   .out_x(trig_x),     .out_y(trig_y)
        );
    end else if (ARCH == 2) begin : g_pipe
        trig_cordic_pipe #(.N_ITER(N_ITER)) u_trig (
            .clk, .rst, .in_valid, .in_ready, .mode, .theta, .x, .y,
            .out_valid(trig_valid), .out_cos(trig_cos), .out_sin(trig_sin),
            .out_mode(trig_mode),   .out_x(trig_x),     .out_y(trig_y)
        );
    end

    // ---- common vector datapath --------------------------------------------
    park_datapath u_dp (
        .clk, .rst,
        .in_valid(trig_valid), .in_mode(trig_mode),
        .in_x(trig_x),         .in_y(trig_y),
        .in_cos(trig_cos),     .in_sin(trig_sin),
        .out_valid, .u, .v
    );

endmodule : park_core
`default_nettype wire
