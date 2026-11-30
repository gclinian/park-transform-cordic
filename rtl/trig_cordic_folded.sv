`default_nettype none
// trig_cordic_folded -- word-serial (folded) circular CORDIC: one micro-rotation
// datapath reused N_ITER times per angle (docs/DESIGN.md section 3.5).
//
// Latency N_ITER+2 register stages (load, N_ITER iterations, coefficient
// register), initiation interval N_ITER+1, in_ready = ~busy.
//
//   theta --pre--> [rot x,y,z] --cordic_post(q)--> [out_cos, out_sin]
//                    ^      |
//                    +------+  cordic_step(rot, cnt), applied N_ITER times
//   q, mode, x, y --> [held] -----------------------> [out_mode, out_x, out_y]
//
//   edge E          accept: rot <= (X0[N], 0, z0), cnt <= 0, busy <= 1, held <= inputs
//   edge E+1..E+N   rot <= cordic_step(rot, cnt), cnt <= cnt+1; last one: busy <= 0, done <= 1
//   edge E+N+1      out_* <= cordic_post(rot, q), out_valid <= done; may accept again
//
// The shift amount and arctangent of the shared step come from the iteration
// counter, so the engine has two variable shifters (x and y) and one ATAN
// multiplexer.
module trig_cordic_folded
    import park_pkg::*;
    import cordic_common::*;
#(
    parameter int N_ITER = 14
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

    localparam int               CNT_W = (N_ITER > 1) ? $clog2(N_ITER) : 1;
    localparam logic [CNT_W-1:0] LAST  = CNT_W'(N_ITER - 1);

    logic             busy;    // micro-rotations in progress
    logic             done;    // rot holds a finished rotation for one cycle
    logic [CNT_W-1:0] cnt;     // index of the micro-rotation applied at the next edge
    logic             accept;  // input transfer at this edge

    cordic_state_t rot;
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
                cnt  <= cnt + CNT_W'(1);
            end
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
            rot <= cordic_step(rot, ITER_W'(cnt));
        end
    end

    // ---- coefficient register ----------------------------------------------
    // Loads every cycle; out_valid marks the one cycle that carries a result.
    // It samples the held copy before an accept at the same edge replaces it.
    assign coef = cordic_post(rot.x, rot.y, held.quad);

    always_ff @(posedge clk) begin
        if (rst) out_valid <= 1'b0;
        else     out_valid <= done;
    end

    always_ff @(posedge clk) begin
        out_cos  <= coef.cos;
        out_sin  <= coef.sin;
        out_mode <= held.mode;
        out_x    <= held.x;
        out_y    <= held.y;
    end

endmodule : trig_cordic_folded
`default_nettype wire
