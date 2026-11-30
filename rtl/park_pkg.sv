`default_nettype none
// park_pkg -- fixed-point formats of the Park core and the one definition of
// rounding and saturation (docs/DESIGN.md section 3).
//
// Combinational definitions only: no registers, latency 0.
//
//   theta   A = 16-bit unsigned full-turn code, k -> 2*pi*k/2^A rad
//   x, y, u, v        signed Q2.14   (W  = 16, F  = 14)
//   cos, sin          signed Q2.16   (CW = 18, CF = 16), +1.0 = 2^16 exactly
//   product x*cos     signed PW = W+CW = 34 bit, scale 2^-(F+CF) = 2^-30
//   sum of products   signed SW = PW+1 = 35 bit (one carry bit), scale 2^-30
//   CORDIC x/y        signed Q2.22   (XW = 24, XF = 22)
//   CORDIC residual   signed ZW = 24 bit, full turn = 2^ZW units
package park_pkg;

    localparam int A    = 16;
    localparam int W    = 16;
    localparam int F    = 14;
    localparam int CW   = 18;
    localparam int CF   = 16;
    localparam int PW   = W + CW;
    localparam int SW   = PW + 1;
    localparam int XW   = 24;
    localparam int XF   = 22;
    localparam int ZW   = 24;
    localparam int ROMW = CF + 1;  // quarter-wave ROM word: unsigned 0 .. 2^CF

    localparam int NMAX   = park_const_pkg::NMAX;  // largest CORDIC iteration count
    localparam int ITER_W = $clog2(NMAX);          // micro-rotation index width

    localparam logic signed [W-1:0] DATA_MAX = {1'b0, {(W-1){1'b1}}};
    localparam logic signed [W-1:0] DATA_MIN = {1'b1, {(W-1){1'b0}}};

    // rha(v, sh): round to nearest, ties away from zero, dropping sh >= 1
    // fractional bits, i.e. floor((v + 2^(sh-1) - (v < 0)) / 2^sh).
    // v arrives in the widest word that is ever rounded (the SW-bit sum);
    // narrower callers sign-extend into it.  The bias is added one bit wider
    // than v so the addition cannot overflow, then an arithmetic shift drops
    // the fraction.  All SW+1-sh significant bits are returned; each caller
    // narrows the result to a width it can justify.
    function automatic logic signed [SW:0] rha(input logic signed [SW-1:0] v,
                                               input int unsigned         sh);
        logic        [SW:0] bias;
        logic signed [SW:0] biased;
        bias   = ((SW+1)'(1'b1) << (sh - 1)) - (SW+1)'(v[SW-1]);
        biased = (SW+1)'(v) + $signed(bias);
        return biased >>> sh;
    endfunction

    // sat(v, W): clamp a rounded value to the W-bit data word.
    function automatic logic signed [W-1:0] sat_word(input logic signed [SW:0] v);
        logic signed [W-1:0] r;
        if (v > (SW+1)'(DATA_MAX))      r = DATA_MAX;
        else if (v < (SW+1)'(DATA_MIN)) r = DATA_MIN;
        else                            r = W'(v);
        return r;
    endfunction

endpackage : park_pkg
`default_nettype wire
