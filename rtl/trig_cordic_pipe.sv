`default_nettype none
// trig_cordic_pipe -- unrolled (parallel) circular CORDIC: N_ITER copies of the
// shared micro-rotation, one register stage each (docs/DESIGN.md section 3.5).
//
// Latency N_ITER+2 register stages (P0 .. P(N+1)), initiation interval 1,
// in_ready = 1.
//
//   theta -pre-> P0 -step 0-> P1 -step 1-> ... -step N-1-> PN -post-> P(N+1) -> out_cos, out_sin
//                z,q          x,y,z,q                      x,y,q
//   valid, mode, x, y -> P0 --> P1 --> ... --> PN --> P(N+1) -> out_valid, out_mode, out_x, out_y
//
// Stage k = 1..N holds the state after micro-rotation k-1, whose shift amount
// and arctangent are the constants k-1 and ATAN[k-1].  The start vector
// (X0[N], 0) is constant, so P0 stores only z0; PN drops z, which post does
// not use.  Every stage carries valid and the aligned tag (q, mode, x, y).
module trig_cordic_pipe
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

    // Stage registers, indexed by stage number k of Pk.
    logic                 vld   [0:N_ITER];
    cordic_tag_t          tag   [0:N_ITER];
    logic signed [XW-1:0] rot_x [1:N_ITER];
    logic signed [XW-1:0] rot_y [1:N_ITER];
    logic signed [ZW-1:0] rot_z [0:N_ITER-1];
    trig_coef_t           coef;

    assign in_ready = 1'b1;

    // ---- P0: pre-rotation --------------------------------------------------
    // in_ready is constant 1, so every valid request is an input transfer.
    always_ff @(posedge clk) begin
        if (rst) vld[0] <= 1'b0;
        else     vld[0] <= in_valid;
    end

    always_ff @(posedge clk) begin
        rot_z[0]    <= cordic_z0(theta);
        tag[0].quad <= cordic_quadrant(theta);
        tag[0].mode <= mode;
        tag[0].x    <= x;
        tag[0].y    <= y;
    end

    // ---- P1 .. PN: micro-rotations 0 .. N-1 --------------------------------
    for (genvar s = 0; s < N_ITER; s++) begin : g_stage
        cordic_state_t step_in, step_out;

        if (s == 0) begin : g_start
            assign step_in = cordic_init(rot_z[0], N_ITER);
        end else begin : g_chain
            always_comb begin
                step_in.x = rot_x[s];
                step_in.y = rot_y[s];
                step_in.z = rot_z[s];
            end
        end

        assign step_out = cordic_step(step_in, ITER_W'(s));

        always_ff @(posedge clk) begin
            if (rst) vld[s+1] <= 1'b0;
            else     vld[s+1] <= vld[s];
        end

        always_ff @(posedge clk) begin
            rot_x[s+1] <= step_out.x;
            rot_y[s+1] <= step_out.y;
            tag[s+1]   <= tag[s];
        end

        if (s + 1 < N_ITER) begin : g_residual
            always_ff @(posedge clk) rot_z[s+1] <= step_out.z;
        end
    end

    // ---- P(N+1): post-rotation into the coefficient register ---------------
    assign coef = cordic_post(rot_x[N_ITER], rot_y[N_ITER], tag[N_ITER].quad);

    always_ff @(posedge clk) begin
        if (rst) out_valid <= 1'b0;
        else     out_valid <= vld[N_ITER];
    end

    always_ff @(posedge clk) begin
        out_cos  <= coef.cos;
        out_sin  <= coef.sin;
        out_mode <= tag[N_ITER].mode;
        out_x    <= tag[N_ITER].x;
        out_y    <= tag[N_ITER].y;
    end

endmodule : trig_cordic_pipe
`default_nettype wire
