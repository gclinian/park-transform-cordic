`default_nettype none
// trig_lut -- quarter-wave sine-table engine: theta -> (cos, sin) in Q2.16
// (docs/DESIGN.md section 3.4).
//
// Latency 2 register stages (L1, L2), initiation interval 1, in_ready = 1.
//
//   g = theta[15:14-M] = {q, i},  M = LUT_BITS
//   i       -> u_rom_a: a = SIN_ROM[i]       -> L1 -+
//   2^M - i -> u_rom_b: b = SIN_ROM[2^M - i] -> L1 -+-> signs by q -> L2 -> out_cos, out_sin
//   q --------------------------------------> L1 -+
//   valid, mode, x, y ----------------------> L1 ----------------> L2 -> out_valid, out_mode,
//                                                                         out_x, out_y
//
// Truncating theta to the 2^(M+2)-point grid before the quadrant split makes
// the axes exact: i = 0 reads SIN_ROM[0] = 0 and SIN_ROM[2^M] = 2^16.
module trig_lut
    import park_pkg::*;
#(
    parameter int LUT_BITS = 8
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

    localparam int M = LUT_BITS;

    // ---- phase grid and the two ROM reads ----------------------------------
    logic [M+1:0]    phase_grid;
    logic [M:0]      addr_a, addr_b;
    logic [ROMW-1:0] rom_a, rom_b;

    assign in_ready   = 1'b1;
    assign phase_grid = theta[A-1 -: M+2];
    assign addr_a     = {1'b0, phase_grid[M-1:0]};
    assign addr_b     = {1'b1, {M{1'b0}}} - addr_a;  // 2^M - i, in 1 .. 2^M

    sin_rom #(.LUT_BITS(M)) u_rom_a (.addr(addr_a), .data(rom_a));
    sin_rom #(.LUT_BITS(M)) u_rom_b (.addr(addr_b), .data(rom_b));

    // ---- stage L1: ROM read register ---------------------------------------
    logic                valid_l1;
    logic [ROMW-1:0]     a_l1, b_l1;
    logic [1:0]          quad_l1;
    logic                mode_l1;
    logic signed [W-1:0] x_l1, y_l1;

    // in_ready is constant 1, so every valid request is an input transfer.
    always_ff @(posedge clk) begin
        if (rst) valid_l1 <= 1'b0;
        else     valid_l1 <= in_valid;
    end

    always_ff @(posedge clk) begin
        a_l1    <= rom_a;
        b_l1    <= rom_b;
        quad_l1 <= phase_grid[M+1:M];
        mode_l1 <= mode;
        x_l1    <= x;
        y_l1    <= y;
    end

    // ---- stage L2: quadrant reconstruction ---------------------------------
    // ROM words are unsigned; zero-extend to the signed coefficient width
    // first, then negate (|a|, |b| <= 2^16, so the negation fits CW bits).
    logic signed [CW-1:0] a_pos, b_pos, a_neg, b_neg;

    assign a_pos = $signed({1'b0, a_l1});
    assign b_pos = $signed({1'b0, b_l1});
    assign a_neg = -a_pos;
    assign b_neg = -b_pos;

    always_ff @(posedge clk) begin
        if (rst) out_valid <= 1'b0;
        else     out_valid <= valid_l1;
    end

    always_ff @(posedge clk) begin
        case (quad_l1)
            2'd0: begin out_cos <= b_pos; out_sin <= a_pos; end
            2'd1: begin out_cos <= a_neg; out_sin <= b_pos; end
            2'd2: begin out_cos <= b_neg; out_sin <= a_neg; end
            2'd3: begin out_cos <= a_pos; out_sin <= b_neg; end
        endcase
        out_mode <= mode_l1;
        out_x    <= x_l1;
        out_y    <= y_l1;
    end

endmodule : trig_lut
`default_nettype wire
