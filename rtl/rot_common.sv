`default_nettype none
// rot_common -- the combinational pieces of the multiplier-free vector
// rotator (docs/DESIGN.md section 9.2), shared by park_rot_folded and
// park_rot_pipe.  Both schedules call exactly these functions, so equal
// N_ITER gives bit-identical results by construction; they differ only in
// where the registers sit.
//
// Combinational only: no registers, latency 0.
//
//   pre    phi = mode ? theta : -theta (forward mode rotates by -theta);
//          quadrant q = phi[15:14] and residual z0 as cordic_common does for
//          theta; x, y times 1/K_N (the constant X0[N] = round(2^XF/K_N)),
//          rounded once to Q3.22, then turned by q * 90 degrees
//   step i (x, y, z) -> (x - d(y>>>i), y + d(x>>>i), z - d ATAN[i]), d = sign(z):
//          the micro-rotation of cordic_common on the wider RW-bit word
//   post   u = sat(rha(x_N, RF-F), W), v = sat(rha(y_N, RF-F), W): rounded once, then clamped
//
//   rotation x, y     signed Q3.22   (RW = 25, RF = 22): the rotated vector reaches norm 2*sqrt(2)
//   gain product      signed GPW = W+XW = 40 bit, scale 2^-(F+XF) = 2^-36
//   residual phase    signed ZW = 24 bit, full turn = 2^ZW units, as in cordic_common
package rot_common;

    import park_pkg::*;
    import cordic_common::cordic_quadrant;
    import cordic_common::cordic_z0;

    localparam int RW  = 25;
    localparam int RF  = 22;
    localparam int GPW = W + XW;

    // Rotation state: x, y in Q3.22, residual phase z (full turn = 2^ZW).
    typedef struct packed {
        logic signed [RW-1:0] x;
        logic signed [RW-1:0] y;
        logic signed [ZW-1:0] z;
    } rot_state_t;

    // Pre-rotation, part 1: the rotation angle.  Inverse mode rotates (x, y)
    // by +theta, forward mode by -theta; the phase code wraps, so -theta is
    // its two's complement modulo 2^A.
    function automatic logic [A-1:0] rot_angle(input logic [A-1:0] theta,
                                               input logic         mode);
        return mode ? theta : A'(-theta);
    endfunction

    // Pre-rotation, part 2: one input component times X0[N], the start value
    // of cordic_common (X0[N] = round(2^XF / K_N), i.e. 1/K_N in Q2.22), so
    // the gain K_N of n_iter micro-rotations is removed before they run.  The
    // Q2.14 x Q2.22 product is kept at full width and rounded once to Q3.22
    // by rha of park_pkg, written out here for the GPW-bit product
    // (park_pkg::rha takes at most SW bits): bias added one bit wider, then
    // an arithmetic shift.  X0[N] > 0, so the product is negative exactly
    // when v is, and rha's sign term is taken from v rather than from the
    // finished product; the bias then joins the multiplier's adder tree
    // instead of waiting for its carry chain.
    // n_iter is a parameter at every call, so this is a multiplication by a
    // constant, which synthesis builds from shifts and adds.
    // |v| <= 2^(W-1) = 2 * 2^F, so |result| <= 2 X0[N] < 2^(RW-2).
    function automatic logic signed [RW-1:0] rot_scale(input logic signed [W-1:0] v,
                                                       input int unsigned         n_iter);
        logic signed [GPW:0] biased;
        biased = (GPW+1)'(v) * (GPW+1)'(park_const_pkg::cordic_x0(n_iter))
                 + (GPW+1)'(1 << (F + XF - RF - 1)) - $signed((GPW+1)'(v[W-1]));
        return RW'(biased >>> (F + XF - RF));
    endfunction

    // Pre-rotation: the start state for rotating (x, y) by phi.  The scaled
    // vector (xs, ys) is turned by q * 90 degrees, which only swaps and
    // negates; the residual phase z0 in [0, 90) deg is left to the
    // micro-rotations:
    //   q=0: ( xs,  ys)   q=1: (-ys,  xs)   q=2: (-xs, -ys)   q=3: ( ys, -xs)
    // |xs|, |ys| < 2^(RW-2), so the negations fit RW bits; they are still
    // computed one bit wider before they are narrowed.
    function automatic rot_state_t rot_init(input logic [A-1:0]        theta,
                                            input logic                mode,
                                            input logic signed [W-1:0] x,
                                            input logic signed [W-1:0] y,
                                            input int unsigned         n_iter);
        logic [A-1:0]         phi;
        logic signed [RW-1:0] xs, ys;
        logic signed [RW:0]   xs_neg, ys_neg;
        rot_state_t           s;
        phi    = rot_angle(theta, mode);
        xs     = rot_scale(x, n_iter);
        ys     = rot_scale(y, n_iter);
        xs_neg = -((RW+1)'(xs));
        ys_neg = -((RW+1)'(ys));
        case (cordic_quadrant(phi))
            2'd0: begin s.x = xs;          s.y = ys;          end
            2'd1: begin s.x = RW'(ys_neg); s.y = xs;          end
            2'd2: begin s.x = RW'(xs_neg); s.y = RW'(ys_neg); end
            2'd3: begin s.x = ys;          s.y = RW'(xs_neg); end
        endcase
        s.z = cordic_z0(phi);
        return s;
    endfunction

    // Micro-rotation i: the step of cordic_common (cordic_step) with x and y
    // RW bits wide, written out again because a package function cannot take
    // the width as a parameter and Design Compiler reads no parameterized
    // class; change both together.  The integer model asserts that no value
    // leaves RW (x, y) or ZW (z) bits, so the wrap-around arithmetic is exact.
    // The fields are copied to signed locals so the shifts are arithmetic
    // regardless of how a tool types packed-struct members.
    //
    // d = +1 when z >= 0.  Each word gets one adder whose second operand is
    // inverted, with a carry-in of 1, where d asks for a subtraction
    // (a - b = a + ~b + 1); an if/else on d would build an adder, a
    // subtractor and a multiplexer per word.  The inverted operand and the
    // carry-in are cast to signed, as the other operand is: the same bits,
    // without a signed/unsigned mix (Design Compiler VER-318).
    function automatic rot_state_t rot_step(input rot_state_t          s,
                                            input logic [ITER_W-1:0] i);
        logic signed [RW-1:0] x, y, x_shr, y_shr;
        logic signed [ZW-1:0] z, angle;
        logic                 d_pos;   // d = +1
        rot_state_t           n;
        x     = s.x;
        y     = s.y;
        z     = s.z;
        x_shr = x >>> i;
        y_shr = y >>> i;
        angle = park_const_pkg::cordic_atan(i);
        d_pos = !z[ZW-1];
        n.x   = x + $signed(y_shr ^ {RW{d_pos}}) + $signed(RW'(d_pos));     // x - d (y >>> i)
        n.y   = y + $signed(x_shr ^ {RW{!d_pos}}) + $signed(RW'(!d_pos));   // y + d (x >>> i)
        n.z   = z + $signed(angle ^ {ZW{d_pos}}) + $signed(ZW'(d_pos));     // z - d ATAN[i]
        return n;
    endfunction

    // Post-rotation: one rotated component from Q3.22 to the Q2.14 data word,
    // rounded once and clamped with the rha and sat of park_pkg, as in
    // park_datapath.
    function automatic logic signed [W-1:0] rot_post(input logic signed [RW-1:0] v);
        return sat_word(rha(SW'(v), RF - F));
    endfunction

endpackage : rot_common
`default_nettype wire
