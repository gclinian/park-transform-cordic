`timescale 1ps/1ps
`default_nettype none
// gls_clock -- second top-level module of the timing-annotated and the
// switching-activity runs of the gate-level track (syn/gls/).
//
// tb_park_core generates a fixed 10 ns clock from a localparam, which neither
// the harness nor a plusarg can change.  This module runs next to it as a
// second top and forces tb_park_core.clk to a clock of +period_ps=<ps>, so the
// unchanged testbench, command protocol and edge convention run at any
// period.  Rising edge k (counted from 0, as the testbench counts them) is at
// time (period_ps - period_ps / 2) + k * period_ps.
//
// With +saif=<path> +saif_from=<edge> +saif_to=<edge> it also records the
// switching activity of tb_park_core.dut from 1 ps before rising edge
// saif_from until 1 ps before rising edge saif_to (so exactly the clock
// cycles saif_from .. saif_to-1) and writes it as a SAIF file.  The command
// stream must keep the simulation running past edge saif_to.  With
// +lib_saif=<path> as well, it first reads that library forward SAIF (Design
// Compiler's lib2saif of the cell library), so the SAIF holds state- and
// path-dependent toggle counts and durations (COND and IOPATH entries) for
// every cell whose power the library describes per condition, such as the
// flip-flops' clock-pin power with D equal to or different from Q.  Without
// it the SAIF holds only toggle counts and static probabilities per net, and
// the power analysis has to assume that the pins of a cell are independent.
//
// With +max_x_edges=<n> it ends the simulation at the n-th rising edge, reset
// edges not counted, at which in_ready or out_valid of the DUT is unknown.  A
// netlist whose control state went to X after a timing violation would
// otherwise make the testbench wait out its timeout for every request.  The
// testbench flushes every event line, so the events up to that edge remain.
//
// The testbench's in_ready probe (docs/DESIGN.md 5) inverts the in_valid the
// DUT sees for PROBE_NS = 1 ns from every falling edge of the clock: the
// middle of the low phase of its own 10 ns clock.  Under a forced clock whose
// low phase is shorter than that (below 2 ns) the window spans the next
// rising edge, and the DUT would accept requests the testbench never made.
// This module therefore holds the probe off, as the testbench itself does
// while it dumps a VCD.  The functional runs of syn/gls/functional.py keep
// the probe, at the testbench's own clock.
//
// SDF annotation is done at compile time (vcs -sdf), not here.
module gls_clock;

    initial force tb_park_core.probe_ready = 1'b0;

    longint unsigned period_ps;
    longint unsigned low_ps;
    logic            clk = 1'b0;

    function automatic longint unsigned edge_time(input longint unsigned k);
        return low_ps + k * period_ps;
    endfunction

    initial begin : clock
        if (!$value$plusargs("period_ps=%d", period_ps) || period_ps < 2)
            $fatal(1, "gls_clock: +period_ps=<ps> (at least 2) is required");
        low_ps = period_ps - period_ps / 2;
        force tb_park_core.clk = clk;
        forever begin
            #(low_ps) clk = 1'b1;
            #(period_ps - low_ps) clk = 1'b0;
        end
    end

    initial begin : activity
        string           saif_path;
        string           lib_saif_path;
        longint unsigned saif_from;
        longint unsigned saif_to;
        if ($value$plusargs("saif=%s", saif_path)) begin
            if (!$value$plusargs("saif_from=%d", saif_from)
                || !$value$plusargs("saif_to=%d", saif_to) || saif_to <= saif_from || saif_from < 1)
                $fatal(1, "gls_clock: +saif needs +saif_from=<edge> >= 1 and +saif_to=<edge> > saif_from");
            #0;    // period_ps is read by the clock block in the same time step
            if ($value$plusargs("lib_saif=%s", lib_saif_path)) begin
                $read_lib_saif(lib_saif_path);
                $display("gls_clock: library forward SAIF read");
            end
            $set_gate_level_monitoring("on");
            $set_toggle_region(tb_park_core.dut);
            #(edge_time(saif_from) - 1);
            $toggle_start;
            #(edge_time(saif_to) - edge_time(saif_from));
            $toggle_stop;
            $toggle_report(saif_path, 1.0e-12, "tb_park_core.dut");
            $display("gls_clock: SAIF of edges %0d..%0d written", saif_from, saif_to - 1);
        end
    end

    int unsigned max_x_edges = 0;
    int unsigned x_edges     = 0;

    initial void'($value$plusargs("max_x_edges=%d", max_x_edges));

    // Sampled in the same time step as the testbench samples, before any
    // nonblocking update of that edge.
    always @(posedge clk) begin
        if (max_x_edges > 0 && tb_park_core.rst === 1'b0
            && $isunknown({tb_park_core.in_ready, tb_park_core.out_valid})) begin
            x_edges++;
            if (x_edges >= max_x_edges) begin
                $display("gls_clock: stopped at %0d edges with unknown in_ready or out_valid",
                         x_edges);
                $finish;
            end
        end
    end

endmodule : gls_clock
`default_nettype wire
