// Deliberately wrong stand-in for a park_core netlist: in_ready is in_valid,
// the combinational dependence docs/DESIGN.md 4.1 forbids.  It is compiled
// like a gate-level netlist (+define+GLS) to show that the testbench's
// in_ready probe reports the violation; nothing else about it matters.
module park_core (
    input  wire               clk,
    input  wire               rst,
    input  wire               in_valid,
    output wire               in_ready,
    input  wire               mode,
    input  wire        [15:0] theta,
    input  wire signed [15:0] x,
    input  wire signed [15:0] y,
    output reg                out_valid,
    output reg  signed [15:0] u,
    output reg  signed [15:0] v
);
    assign in_ready = in_valid;
    always @(posedge clk) begin
        out_valid <= 1'b0;
        u         <= 16'sd0;
        v         <= 16'sd0;
    end
endmodule
