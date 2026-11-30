`default_nettype none
// cordic_common -- the combinational pieces of the circular CORDIC rotation
// (docs/DESIGN.md section 3.5), shared by trig_cordic_folded and
// trig_cordic_pipe.  Both schedules call exactly these functions, so equal
// N_ITER gives bit-identical coefficients by construction; they differ only
// in where the registers sit.  UNROLL (section 9.1) only changes how many
// steps one clock period chains, never the steps themselves.
//
// Combinational only: no registers, latency 0.
//
//   pre    theta -> quadrant q = theta[15:14], z0 = theta[13:0] in 2^ZW-per-turn
//          units (first quadrant), start vector (X0[N], 0)
//   step i (x, y, z) -> (x - d(y>>>i), y + d(x>>>i), z - d ATAN[i]), d = sign(z)
//   post   round x_N, y_N to Q2.16, then rotate by q * 90 degrees
//   index  micro-rotation of copy j in rotation cycle c of an unrolled folded engine
//
// rot_common::rot_step repeats the step on the wider word of the rotator cores
// (section 9.2); change both together.
package cordic_common;

    import park_pkg::*;

    // Rotation state: x, y in Q2.22, residual phase z (full turn = 2^ZW).
    typedef struct packed {
        logic signed [XW-1:0] x;
        logic signed [XW-1:0] y;
        logic signed [ZW-1:0] z;
    } cordic_state_t;

    // Transaction fields that travel with a rotation: the quadrant for the
    // post-rotation and the operands of the vector datapath.
    typedef struct packed {
        logic [1:0]          quad;
        logic                mode;
        logic signed [W-1:0] x;
        logic signed [W-1:0] y;
    } cordic_tag_t;

    typedef struct packed {
        logic signed [CW-1:0] cos;
        logic signed [CW-1:0] sin;
    } trig_coef_t;

    // Pre-rotation, part 1: the quadrant, restored by cordic_post.
    function automatic logic [1:0] cordic_quadrant(input logic [A-1:0] theta);
        return theta[A-1 -: 2];
    endfunction

    // Pre-rotation, part 2: the angle inside the quadrant, rescaled from
    // 2^A to 2^ZW units per turn.  It lies in [0, 2^(ZW-2)), i.e. [0, 90) deg.
    function automatic logic signed [ZW-1:0] cordic_z0(input logic [A-1:0] theta);
        return $signed({2'b00, theta[A-3:0], {(ZW-A){1'b0}}});
    endfunction

    // Pre-rotation, part 3: start vector (1/K_N, 0), pre-scaled by the gain of
    // exactly n_iter micro-rotations so that (x_N, y_N) ~ (cos, sin) * 2^XF.
    function automatic cordic_state_t cordic_init(input logic signed [ZW-1:0] z0,
                                                  input int unsigned          n_iter);
        cordic_state_t s;
        s.x = park_const_pkg::cordic_x0(n_iter);
        s.y = '0;
        s.z = z0;
        return s;
    endfunction

    // Micro-rotation i, rotating towards z = 0.  Everything stays in XW/ZW-bit
    // two's complement; the integer model asserts that no value leaves that
    // range, so the wrap-around arithmetic is exact.  The fields are copied to
    // signed locals so the shifts are arithmetic regardless of how a tool
    // types packed-struct members.
    //
    // d = +1 when z >= 0.  Each word gets one adder whose second operand is
    // inverted, with a carry-in of 1, where d asks for a subtraction
    // (a - b = a + ~b + 1); an if/else on d would build an adder, a
    // subtractor and a multiplexer per word.  The inverted operand and the
    // carry-in are cast to signed, as the other operand is: the same bits,
    // without a signed/unsigned mix (Design Compiler VER-318).
    function automatic cordic_state_t cordic_step(input cordic_state_t     s,
                                                  input logic [ITER_W-1:0] i);
        logic signed [XW-1:0] x, y, x_shr, y_shr;
        logic signed [ZW-1:0] z, angle;
        logic                 d_pos;   // d = +1
        cordic_state_t        n;
        x     = s.x;
        y     = s.y;
        z     = s.z;
        x_shr = x >>> i;
        y_shr = y >>> i;
        angle = park_const_pkg::cordic_atan(i);
        d_pos = !z[ZW-1];
        n.x   = x + $signed(y_shr ^ {XW{d_pos}}) + $signed(XW'(d_pos));     // x - d (y >>> i)
        n.y   = y + $signed(x_shr ^ {XW{!d_pos}}) + $signed(XW'(!d_pos));   // y + d (x >>> i)
        n.z   = z + $signed(angle ^ {ZW{d_pos}}) + $signed(ZW'(d_pos));     // z - d ATAN[i]
        return n;
    endfunction

    // Micro-rotation applied in rotation cycle c by copy j of a folded engine
    // (trig_cordic_folded, park_rot_folded) that chains `unroll` copies of the
    // step per clock (docs/DESIGN.md section 9.1): c*unroll + j.  With one copy
    // the cycle counter is the index itself (two shifters, for x and y, and
    // one ATAN multiplexer over all n_iter indices).  With several, copy j
    // only ever applies j, j+unroll, j+2*unroll, ... < n_iter, so its index is
    // a table of those few values on c and its ATAN multiplexer shrinks to
    // them; its shifters are still full barrel shifters on the index, behind
    // the table.
    // The cycle in which copy j passes its input through, and counter values
    // that never occur while rotating, read the c = 0 entry.
    function automatic logic [ITER_W-1:0] cordic_unrolled_index(input logic [ITER_W-1:0] c,
                                                                input int unsigned       j,
                                                                input int unsigned       unroll,
                                                                input int unsigned       n_iter);
        logic [ITER_W-1:0] i;
        if (unroll == 1) begin
            i = c;
        end else begin
            i = ITER_W'(j);
            for (int unsigned k = 1; k < NMAX; k++)
                if (k * unroll + j < n_iter && c == ITER_W'(k)) i = ITER_W'(k * unroll + j);
        end
        return i;
    endfunction

    // Post-rotation.  x_N and y_N are rounded from Q2.22 to Q2.16 before any
    // sign change; the quadrant then maps the first-quadrant pair (xr, yr):
    //   q=0: ( xr,  yr)   q=1: (-yr,  xr)   q=2: (-xr, -yr)   q=3: ( yr, -xr)
    // |x_N|, |y_N| stay within 2^XF plus a few LSB (model-asserted), so the
    // rounded values and their negations fit CW bits; negation is still
    // computed one bit wider before it is narrowed.
    function automatic trig_coef_t cordic_post(input logic signed [XW-1:0] x_n,
                                               input logic signed [XW-1:0] y_n,
                                               input logic [1:0]           quad);
        logic signed [CW-1:0] xr, yr;
        logic signed [CW:0]   xr_neg, yr_neg;
        trig_coef_t           c;
        xr     = CW'(rha(SW'(x_n), XF - CF));
        yr     = CW'(rha(SW'(y_n), XF - CF));
        xr_neg = -((CW+1)'(xr));
        yr_neg = -((CW+1)'(yr));
        case (quad)
            2'd0: begin c.cos = xr;          c.sin = yr;          end
            2'd1: begin c.cos = CW'(yr_neg); c.sin = xr;          end
            2'd2: begin c.cos = CW'(xr_neg); c.sin = CW'(yr_neg); end
            2'd3: begin c.cos = yr;          c.sin = CW'(xr_neg); end
        endcase
        return c;
    endfunction

endpackage : cordic_common
`default_nettype wire
