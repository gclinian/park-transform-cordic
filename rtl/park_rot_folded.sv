`default_nettype none
// park_rot_folded -- folded multiplier-free Park core: a rotation-mode CORDIC
// turns the input vector itself, UNROLL chained micro-rotations per clock,
// C = ceil(N_ITER/UNROLL) rotation cycles per transaction (docs/DESIGN.md
// sections 9.1, 9.2).  No coefficient datapath and no general multiplier: the
// CORDIC gain is removed by the constant X0[N] in pre.
//
// Latency C+2 register stages (load, C rotation cycles, output register),
// initiation interval C+1, in_ready = ~busy.
//
//   mode, theta, x, y --rot_init--> [rot x,y,z] --rot_post--> [u, v]
//                                     ^      |
//                                     +------+  UNROLL chained rot_step copies, applied C times
//
//   edge E          accept: rot <= rot_init(theta, mode, x, y), cnt <= 0, busy <= 1
//   edge E+1..E+C   rot <= micro-rotations cnt*U .. cnt*U+U-1 of rot, cnt <= cnt+1;
//                   last one: busy <= 0, done <= 1
//   edge E+C+1      u, v <= rot_post(rot), out_valid <= done; may accept again
//
// HOLD_OUT = 1 (the default; park_core passes HOLD_COEF) loads the output
// register only at edge E+C+1, so u and v hold the last result instead of
// following every intermediate rotation state; HOLD_OUT = 0 loads it on every
// edge, as trig_cordic_folded's HOLD_COEF = 0 does.  Outputs and cycles are
// the same either way (out_valid marks the result).
//
// Control, chain and per-copy indices (cordic_unrolled_index) are a copy of
// trig_cordic_folded's on the wider rotation word; change both together.
// Nothing travels with the rotation: x and y are the data being rotated, and
// mode only steers pre.
module park_rot_folded
    import park_pkg::*;
    import cordic_common::cordic_unrolled_index;
    import rot_common::*;
#(
    parameter int N_ITER   = 14,
    parameter int UNROLL   = 1,     // micro-rotations per clock, 1 .. N_ITER
    parameter bit HOLD_OUT = 1'b1   // output register loads only with a result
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

    localparam int               C     = (N_ITER + UNROLL - 1) / UNROLL;  // rotation cycles
    localparam int               CNT_W = (C > 1) ? $clog2(C) : 1;
    localparam logic [CNT_W-1:0] LAST  = CNT_W'(C - 1);

    logic             busy;    // micro-rotations in progress
    logic             done;    // rot holds a finished rotation for one cycle
    logic [CNT_W-1:0] cnt;     // rotation cycle applied at the next edge
    logic             accept;  // input transfer at this edge

    rot_state_t rot;
    rot_state_t chain [0:UNROLL];  // chain[j] enters copy j; chain[UNROLL] is the next rot

    assign in_ready = !busy;
    assign accept   = in_valid && in_ready && !rst;

    // ---- control -----------------------------------------------------------
    always_ff @(posedge clk) begin
        if (rst) begin
            busy <= 1'b0;
            done <= 1'b0;
            cnt  <= '0;
        end else begin
            done <= busy && (cnt == LAST);
            if (accept) begin
                busy <= 1'b1;
                cnt  <= '0;
            end else if (busy) begin
                busy <= (cnt != LAST);
                cnt  <= cnt + 1'b1;   // not CNT_W'(1): signed, DC warns VER-318 at CNT_W = 1
            end
        end
    end

    // ---- one rotation cycle: UNROLL chained micro-rotations ----------------
    assign chain[0] = rot;

    for (genvar j = 0; j < UNROLL; j++) begin : g_copy
        rot_state_t step_out;

        assign step_out = rot_step(chain[j],
                                   cordic_unrolled_index(ITER_W'(cnt), j, UNROLL, N_ITER));

        if ((C - 1) * UNROLL + j < N_ITER) begin : g_rotate
            assign chain[j+1] = step_out;
        end else begin : g_pass_last   // micro-rotation >= N_ITER in the last cycle
            assign chain[j+1] = (cnt == LAST) ? chain[j] : step_out;
        end
    end

    // ---- rotation registers ------------------------------------------------
    always_ff @(posedge clk) begin
        if (accept)    rot <= rot_init(theta, mode, x, y, N_ITER);
        else if (busy) rot <= chain[UNROLL];
    end

    // ---- output register ---------------------------------------------------
    // out_valid marks the one cycle that carries a result: the edge at which
    // done is high.  With HOLD_OUT the register loads at that edge only and
    // holds the result in between; without, it loads on every edge.  It
    // samples rot before an accept at the same edge replaces it.  The two
    // cases are separate blocks, as in trig_cordic_folded.
    always_ff @(posedge clk) begin
        if (rst) out_valid <= 1'b0;
        else     out_valid <= done;
    end

    if (HOLD_OUT) begin : g_hold
        always_ff @(posedge clk) begin
            if (done) begin
                u <= rot_post(rot.x);
                v <= rot_post(rot.y);
            end
        end
    end else begin : g_every_edge
        always_ff @(posedge clk) begin
            u <= rot_post(rot.x);
            v <= rot_post(rot.y);
        end
    end

endmodule : park_rot_folded
`default_nettype wire
