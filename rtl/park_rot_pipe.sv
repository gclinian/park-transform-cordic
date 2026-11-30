`default_nettype none
// park_rot_pipe -- pipelined multiplier-free Park core: a rotation-mode CORDIC
// turns the input vector itself, one register stage per UNROLL chained
// micro-rotations (docs/DESIGN.md sections 9.1, 9.2).  No coefficient
// datapath and no general multiplier: the CORDIC gain is removed by the
// constant X0[N] in pre.
//
// Latency C+2 register stages (R0 .. R(C+1)), C = ceil(N_ITER/UNROLL),
// initiation interval 1, in_ready = 1.
//
//   mode, theta, x, y -pre-> R0 -steps 0..U-1-> R1 -> ... -steps ..N-1-> RC -post-> R(C+1) -> u, v
//                            x,y,z              x,y,z                    x,y
//   valid -----------------> R0 --> R1 --> ... --> RC --> R(C+1) -> out_valid
//
// Stage k = 1..C holds the state after micro-rotations (k-1)*UNROLL ..
// min(k*UNROLL, N_ITER)-1, chained combinationally; their shift amounts and
// arctangents are constants.  RC drops z, which post does not use.  Every
// stage carries valid and nothing else: x and y are the data being rotated,
// and mode only steers pre.  The stage loop is a copy of trig_cordic_pipe's
// on the wider rotation word; change both together.
module park_rot_pipe
    import park_pkg::*;
    import rot_common::*;
#(
    parameter int N_ITER = 14,
    parameter int UNROLL = 1      // micro-rotations per register stage, 1 .. N_ITER
) (
    input  wire                 clk,
    input  wire                 rst,
    input  wire                 in_valid,
    output logic                in_ready,
    input  wire                 mode,
    input  wire  [A-1:0]        theta,
    input  wire  signed [W-1:0] x,
    input  wire  signed [W-1:0] y,
    output logic                out_valid,
    output logic signed [W-1:0] u,
    output logic signed [W-1:0] v
);

    // rst is a synchronous reset: Design Compiler keeps it next to each
    // flip-flop instead of folding it into the logic in front (which can
    // leave a gate-level simulation at X under reset, as q & ~q).
    // synopsys sync_set_reset "rst"

    localparam int C = (N_ITER + UNROLL - 1) / UNROLL;  // rotation stages

    // Stage registers, indexed by stage number k of Rk.
    logic                 vld   [0:C];
    logic signed [RW-1:0] rot_x [0:C];
    logic signed [RW-1:0] rot_y [0:C];
    logic signed [ZW-1:0] rot_z [0:C-1];
    rot_state_t           start;

    assign in_ready = 1'b1;

    // ---- R0: pre-rotation --------------------------------------------------
    // in_ready is constant 1, so every valid request is an input transfer.
    assign start = rot_init(theta, mode, x, y, N_ITER);

    always_ff @(posedge clk) begin
        if (rst) vld[0] <= 1'b0;
        else     vld[0] <= in_valid;
    end

    always_ff @(posedge clk) begin
        rot_x[0] <= start.x;
        rot_y[0] <= start.y;
        rot_z[0] <= start.z;
    end

    // ---- R1 .. RC: micro-rotations 0 .. N-1, UNROLL per stage --------------
    for (genvar s = 0; s < C; s++) begin : g_stage
        localparam int FIRST = s * UNROLL;                                 // first micro-rotation
        localparam int STEPS = (N_ITER - FIRST < UNROLL) ? N_ITER - FIRST : UNROLL;

        rot_state_t step_in, step_out;
        rot_state_t chain [0:STEPS];

        always_comb begin
            step_in.x = rot_x[s];
            step_in.y = rot_y[s];
            step_in.z = rot_z[s];
        end

        assign chain[0] = step_in;
        for (genvar j = 0; j < STEPS; j++) begin : g_step
            assign chain[j+1] = rot_step(chain[j], ITER_W'(FIRST + j));
        end
        assign step_out = chain[STEPS];

        always_ff @(posedge clk) begin
            if (rst) vld[s+1] <= 1'b0;
            else     vld[s+1] <= vld[s];
        end

        always_ff @(posedge clk) begin
            rot_x[s+1] <= step_out.x;
            rot_y[s+1] <= step_out.y;
        end

        if (s + 1 < C) begin : g_residual
            always_ff @(posedge clk) rot_z[s+1] <= step_out.z;
        end
    end

    // ---- R(C+1): post-rotation into the output register --------------------
    always_ff @(posedge clk) begin
        if (rst) out_valid <= 1'b0;
        else     out_valid <= vld[C];
    end

    always_ff @(posedge clk) begin
        u <= rot_post(rot_x[C]);
        v <= rot_post(rot_y[C]);
    end

endmodule : park_rot_pipe
`default_nettype wire
