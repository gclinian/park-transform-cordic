// Deliberately broken stand-in for a park_core netlist that never leaves X:
// in_ready and out_valid are unknown on every edge, as in a gate-level run
// whose control state cannot be reset.  It is compiled like a gate-level
// netlist (+define+GLS) to show that the testbench reports unknown values a
// bounded number of times and that such a run counts as failed.
module park_core (
    input  wire               clk,
    input  wire               rst,
    input  wire               in_valid,
    output wire               in_ready,
    input  wire               mode,
    input  wire        [15:0] theta,
    input  wire signed [15:0] x,
    input  wire signed [15:0] y,
    output wire               out_valid,
    output wire signed [15:0] u,
    output wire signed [15:0] v
);
    assign in_ready  = 1'bx;
    assign out_valid = 1'bx;
    assign u         = 16'sbx;
    assign v         = 16'sbx;
endmodule
