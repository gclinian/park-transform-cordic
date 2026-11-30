`default_nettype none
// park_datapath -- the common vector datapath of every architecture: four
// full-width products, one add/subtract per output selected by mode, one
// rounding and one saturation (docs/DESIGN.md section 3.2).
//
// Latency 2 register stages (D1, D2), initiation interval 1.
//
//   x, y, cos, sin -> 4 x (16x18 -> 34 bit) -> D1 -> +/- 35 bit -> rha, sat 16 -> D2 -> u, v
//   valid, mode -----------------------------> D1 - mode picks +/- -------------> D2 -> out_valid
//
//   mode 0 (forward):  su = x cos + y sin    sv = y cos - x sin
//   mode 1 (inverse):  su = x cos - y sin    sv = x sin + y cos
//
// Products are scale 2^-30 (Q2.14 x Q2.16); dropping CF = 16 bits returns to
// Q2.14.  Signs are applied by subtracting a sign-extended product, never by
// negating an input.
module park_datapath
    import park_pkg::*;
(
    input  wire                  clk,
    input  wire                  rst,
    input  wire                  in_valid,
    input  wire                  in_mode,
    input  wire  signed [W-1:0]  in_x,
    input  wire  signed [W-1:0]  in_y,
    input  wire  signed [CW-1:0] in_cos,
    input  wire  signed [CW-1:0] in_sin,
    output logic                 out_valid,
    output logic signed [W-1:0]  u,
    output logic signed [W-1:0]  v
);

    // rst is a synchronous reset: Design Compiler keeps it next to each
    // flip-flop instead of folding it into the logic in front (which can
    // leave a gate-level simulation at X under reset, as q & ~q).
    // synopsys sync_set_reset "rst"

    // ---- stage D1: products ------------------------------------------------
    logic                 valid_d1, mode_d1;
    logic signed [PW-1:0] p_xc, p_ys, p_xs, p_yc;

    always_ff @(posedge clk) begin
        if (rst) valid_d1 <= 1'b0;
        else     valid_d1 <= in_valid;
    end

    always_ff @(posedge clk) begin
        p_xc    <= PW'(in_x) * PW'(in_cos);
        p_ys    <= PW'(in_y) * PW'(in_sin);
        p_xs    <= PW'(in_x) * PW'(in_sin);
        p_yc    <= PW'(in_y) * PW'(in_cos);
        mode_d1 <= in_mode;
    end

    // ---- stage D2: sums, rounding, saturation ------------------------------
    logic signed [SW-1:0] sum_u, sum_v;

    // One adder per output: the product that mode subtracts is sign-extended
    // to SW bits, inverted, and the carry-in adds the 1 of a - b = a + ~b + 1
    // (an if/else on mode would build an adder, a subtractor and a
    // multiplexer per output).  The inverted product and the carry-in are
    // cast to signed, as the other product is: the same bits, without a
    // signed/unsigned mix (Design Compiler VER-318).
    // mode 1: - y sin; mode 0: - x sin
    assign sum_u = SW'(p_xc) + $signed(SW'(p_ys) ^ {SW{mode_d1}})  + $signed(SW'(mode_d1));
    assign sum_v = SW'(p_yc) + $signed(SW'(p_xs) ^ {SW{!mode_d1}}) + $signed(SW'(!mode_d1));

    always_ff @(posedge clk) begin
        if (rst) out_valid <= 1'b0;
        else     out_valid <= valid_d1;
    end

    always_ff @(posedge clk) begin
        u <= sat_word(rha(sum_u, CF));
        v <= sat_word(rha(sum_v, CF));
    end

endmodule : park_datapath
`default_nettype wire
