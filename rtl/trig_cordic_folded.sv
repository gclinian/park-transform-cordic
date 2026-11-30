`default_nettype none
// trig_cordic_folded -- word-serial (folded) circular CORDIC: one micro-rotation
// datapath reused N_ITER times per angle (docs/DESIGN.md section 3.5), or a
// chain of UNROLL of them reused C = ceil(N_ITER/UNROLL) times (section 9.1).
//
// Latency C+2 register stages (load, C rotation cycles, coefficient
// register), initiation interval C+1, in_ready = ~busy.  UNROLL = 1 gives
// C = N_ITER, the baseline schedule.
//
//   theta --pre--> [rot x,y,z] --cordic_post(q)--> [out_cos, out_sin]
//                    ^      |
//                    +------+  UNROLL chained cordic_step copies, applied C times
//   q, mode, x, y --> [held] -----------------------> [out_mode, out_x, out_y]
//
//   edge E          accept: rot <= (X0[N], 0, z0), cnt <= 0, busy <= 1, held <= inputs
//   edge E+1..E+C   rot <= micro-rotations cnt*U .. cnt*U+U-1 of rot, cnt <= cnt+1;
//                   last one: busy <= 0, done <= 1
//   edge E+C+1      out_* <= cordic_post(rot, q), out_valid <= done; may accept again
//
// HOLD_COEF = 1 (the default) loads the coefficient register and its aligned
// mode/x/y copies only at edge E+C+1, so between results the four multipliers
// of park_datapath see constant operands; gate-level power analysis measured
// 170.9 coefficient-input toggles per fold14 transaction when it loaded every
// intermediate rotation state, against 17.9 for pipe14.  HOLD_COEF = 0 loads
// it on every edge, as before, to measure that saving with the same source.
// Outputs and cycles are the same either way (out_valid marks the result).
//
// Copy j of the chain applies micro-rotation cnt*UNROLL + j; its shift amount
// and arctangent come from the cycle counter through cordic_unrolled_index,
// so with UNROLL = 1 the engine has two variable shifters (x and y) and one
// ATAN multiplexer.  With more, every copy has its own: the ATAN multiplexer
// only over the C indices the copy can see, the shifters full barrel shifters.
// When UNROLL does not divide N_ITER, the copies past micro-rotation N_ITER-1
// pass their input through in the last cycle.  park_rot_folded repeats this
// control and chain on the rotator word; change both together.
module trig_cordic_folded
    import park_pkg::*;
    import cordic_common::*;
#(
    parameter int N_ITER    = 14,
    parameter int UNROLL    = 1,     // micro-rotations per clock, 1 .. N_ITER
    parameter bit HOLD_COEF = 1'b1   // coefficient register loads only with a result
) (
    input  wire                  clk,
    input  wire                  rst,
    input  wire                  in_valid,
    output logic                 in_ready,
    input  wire                  mode,
    input  wire  [A-1:0]         theta,
    input  wire  signed [W-1:0]  x,
    input  wire  signed [W-1:0]  y,
    output logic                 out_valid,
    output logic signed [CW-1:0] out_cos,
    output logic signed [CW-1:0] out_sin,
    output logic                 out_mode,
    output logic signed [W-1:0]  out_x,
    output logic signed [W-1:0]  out_y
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

    cordic_state_t rot;
    cordic_state_t chain [0:UNROLL];  // chain[j] enters copy j; chain[UNROLL] is the next rot
    cordic_tag_t   held;
    trig_coef_t    coef;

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
        cordic_state_t step_out;

        assign step_out = cordic_step(chain[j],
                                      cordic_unrolled_index(ITER_W'(cnt), j, UNROLL, N_ITER));

        if ((C - 1) * UNROLL + j < N_ITER) begin : g_rotate
            assign chain[j+1] = step_out;
        end else begin : g_pass_last   // micro-rotation >= N_ITER in the last cycle
            assign chain[j+1] = (cnt == LAST) ? chain[j] : step_out;
        end
    end

    // ---- rotation registers and the held transaction -----------------------
    always_ff @(posedge clk) begin
        if (accept) begin
            rot       <= cordic_init(cordic_z0(theta), N_ITER);
            held.quad <= cordic_quadrant(theta);
            held.mode <= mode;
            held.x    <= x;
            held.y    <= y;
        end else if (busy) begin
            rot <= chain[UNROLL];
        end
    end

    // ---- coefficient register ----------------------------------------------
    // out_valid marks the one cycle that carries a result: the edge at which
    // done is high.  With HOLD_COEF the register loads at that edge only and
    // holds the result in between; without, it loads on every edge.  It
    // samples the held copy before an accept at the same edge replaces it.
    // The two cases are separate blocks, so HOLD_COEF = 0 elaborates exactly
    // the every-edge register (Design Compiler mapped an enable that is
    // constantly true to a slightly different netlist).
    assign coef = cordic_post(rot.x, rot.y, held.quad);

    always_ff @(posedge clk) begin
        if (rst) out_valid <= 1'b0;
        else     out_valid <= done;
    end

    if (HOLD_COEF) begin : g_hold
        always_ff @(posedge clk) begin
            if (done) begin
                out_cos  <= coef.cos;
                out_sin  <= coef.sin;
                out_mode <= held.mode;
                out_x    <= held.x;
                out_y    <= held.y;
            end
        end
    end else begin : g_every_edge
        always_ff @(posedge clk) begin
            out_cos  <= coef.cos;
            out_sin  <= coef.sin;
            out_mode <= held.mode;
            out_x    <= held.x;
            out_y    <= held.y;
        end
    end

endmodule : trig_cordic_folded
`default_nettype wire
