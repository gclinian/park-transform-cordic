`timescale 1ns/1ps
`default_nettype none
// tb_park_core -- command-driven testbench for park_core (docs/DESIGN.md section 5).
//
// One testbench serves batch command files and persistent closed-loop
// sessions.  It reads whitespace-separated commands from +cmd=<path> and
// writes one event per line to +rsp=<path>, flushing after every line; either
// path may be a regular file or a named pipe.  Simulation time does not
// advance while the testbench waits for a command, so a client on a pipe can
// send "T ..." followed by "D" and read events up to the "D" line.
//
//   plusargs  +cmd=<path> +rsp=<path>   command source, event sink (required)
//             +vcd=<path>               dump the testbench and DUT to a VCD file
//                                       (and switch off the in_ready probe)
//             +probe=0                  switch off the in_ready probe (below)
//             +timeout=<edges>          give up waiting for a drain or for an
//                                       acceptance after this many edges (1000)
//   defines   ARCH, LUT_BITS, N_ITER,   park_core parameters (default 0, 8, 14, 1, 1)
//             UNROLL, HOLD_COEF
//             GLS                       instantiate a parameterless synthesized
//                                       park_core netlist instead
//
//   commands  T mode theta x y gap   in_valid low for gap edges, then offer the
//                                    request and hold it until accepted
//             V mode theta x y n     offer the request for n >= 1 edges, accepted
//                                    or not (every acceptance is a transaction)
//             R n                    rst high, in_valid low, for n >= 1 edges
//             X mode theta x y n     rst and in_valid high together for n >= 1 edges
//             I n                    idle n edges
//             D                      idle until nothing accepted is outstanding
//             Q                      finish (so does the end of the command stream)
//   events    A cycle seq mode theta x y   input transfer at edge cycle
//             O cycle u v                  output transfer at edge cycle
//             Z cycle                      rst sampled high at edge cycle
//             D cycle                      drain complete; cycle = last edge simulated
//             E text                       testbench error (timeout, unknown value,
//                                          in_ready following in_valid, malformed
//                                          command); unknown values are reported
//                                          MAX_UNKNOWN_REPORTS times, then once more
//                                          to say that later ones go unreported
//
// Edge convention (docs/DESIGN.md 4.1).  A single process does all the work,
// so monitor and driver cannot race.  At every rising edge it samples the pins
// first: the DUT and this testbench change registers only with nonblocking
// assignments, so the samples are exactly the values the DUT flops capture at
// that edge.  It then reports the transfers of that edge and carries on with
// the command stream, whose nonblocking assignments set the inputs for the
// next edge.  A request that is accepted therefore stays offered with no gap
// when the next command is another "T ... 0", which is what lets a burst of
// such commands measure II = 1.  Rising edges are counted from 0.  In a
// gate-level run the clock-to-output delays of the cell models keep the
// same convention.
//
// in_ready probe (docs/DESIGN.md 4.1: in_ready must not depend
// combinationally on in_valid).  From every falling clock edge the DUT sees
// in_valid inverted for a fifth of the high phase that just ended; if
// in_ready moves meanwhile, an E event reports it (once per run).  The window
// follows the clock: 1 ns of this testbench's own 10 ns clock, and under a
// clock forced from outside (syn/gls/gls_clock.sv) it ends at 60 % of the
// period, so no flop is clocked during the probe and it cannot change what
// happens at an edge.  It is off while a VCD is dumped, so that the waveform
// shows in_valid exactly as driven, and with +probe=0 (docs/DESIGN.md 5 says
// which gate-level runs use that).
`ifndef ARCH
`define ARCH 0
`endif
`ifndef LUT_BITS
`define LUT_BITS 8
`endif
`ifndef N_ITER
`define N_ITER 14
`endif
`ifndef UNROLL
`define UNROLL 1
`endif
`ifndef HOLD_COEF
`define HOLD_COEF 1
`endif

module tb_park_core;

    localparam int CLK_HALF_PERIOD = 5;      // ns; 10 ns clock
    localparam int DEFAULT_TIMEOUT = 1000;   // edges
    localparam int PROBE_FRACTION  = 5;      // in_ready probe window: high phase / this
    // A netlist stuck at X would otherwise write an E line on every edge.
    localparam int MAX_UNKNOWN_REPORTS = 8;

    // ---- DUT ---------------------------------------------------------------
    logic               clk      = 1'b0;
    logic               rst      = 1'b0;
    logic               in_valid = 1'b0;
    logic               mode     = 1'b0;
    logic        [15:0] theta    = '0;
    logic signed [15:0] x        = '0;
    logic signed [15:0] y        = '0;
    wire                in_ready;
    wire                out_valid;
    wire  signed [15:0] u;
    wire  signed [15:0] v;
    logic               flip_in_valid = 1'b0;   // set only by the in_ready probe
    wire                dut_in_valid  = in_valid ^ flip_in_valid;

    always #CLK_HALF_PERIOD clk = ~clk;

`ifdef GLS
    park_core dut (
`else
    park_core #(.ARCH(`ARCH), .LUT_BITS(`LUT_BITS), .N_ITER(`N_ITER), .UNROLL(`UNROLL),
                .HOLD_COEF(`HOLD_COEF)) dut (
`endif
        .clk, .rst, .in_valid(dut_in_valid), .in_ready, .mode, .theta, .x, .y,
        .out_valid, .u, .v
    );

    // ---- event output and edge monitor -------------------------------------
    int cmd_fd;
    int rsp_fd;
    int timeout_edges = DEFAULT_TIMEOUT;
    int cycle         = 0;     // index of the next rising edge
    int seq           = 0;     // input transfers so far
    int outstanding   = 0;     // accepted, neither delivered nor discarded by a reset
    bit accepted;              // an input transfer happened at the most recent edge

    function automatic void emit(input string line);
        $fdisplay(rsp_fd, "%s", line);
        $fflush(rsp_fd);
    endfunction

    // An unknown value on a checked output: reported MAX_UNKNOWN_REPORTS
    // times, then once more to say that later ones are not reported, so a run
    // that cannot leave X still fails (E events) with a short event log.
    int unknown_reports = 0;

    function automatic void report_unknown(input string what);
        if (unknown_reports < MAX_UNKNOWN_REPORTS)
            emit($sformatf("E unknown value on %s at edge %0d", what, cycle));
        else if (unknown_reports == MAX_UNKNOWN_REPORTS)
            emit($sformatf({"E unknown values reported %0d times; those from edge %0d on ",
                            "are not reported"}, MAX_UNKNOWN_REPORTS, cycle));
        if (unknown_reports <= MAX_UNKNOWN_REPORTS) unknown_reports++;
    endfunction

    // Wait for the next rising edge and report its transfers.  A reset edge
    // carries no transfer and discards everything outstanding.
    task automatic tick();
        @(posedge clk);
        accepted = 1'b0;
        if (rst) begin
            emit($sformatf("Z %0d", cycle));
            outstanding = 0;
        end else begin
            if ($isunknown({in_ready, out_valid}))
                report_unknown("in_ready or out_valid");
            if (in_valid && in_ready === 1'b1) begin
                emit($sformatf("A %0d %0d %0d %0d %0d %0d", cycle, seq, mode, theta, x, y));
                seq++;
                outstanding++;
                accepted = 1'b1;
            end
            if (out_valid === 1'b1) begin
                if ($isunknown({u, v}))
                    report_unknown("u or v");
                emit($sformatf("O %0d %0d %0d", cycle, u, v));
                if (outstanding > 0) outstanding--;
            end
        end
        cycle++;
    endtask

    // ---- in_ready probe (see the header) -----------------------------------
    bit      probe_ready = 1'b1;   // cleared by +probe=0, +vcd, or the first report
    realtime last_rise   = 0.0;    // time of the latest rising edge of clk

    always @(posedge clk) last_rise = $realtime;

    // cycle > 0 skips the clock's initial X -> 0, which simulators differ on
    // treating as a falling edge; by then last_rise holds rising edge 0.
    always @(negedge clk) begin : in_ready_probe
        logic    ready_before;
        realtime window;
        if (probe_ready && cycle > 0) begin
            window        = ($realtime - last_rise) / PROBE_FRACTION;
            ready_before  = in_ready;
            flip_in_valid = 1'b1;
            #(window);
            if (in_ready !== ready_before) begin
                emit($sformatf("E in_ready follows in_valid combinationally before edge %0d",
                               cycle));
                probe_ready = 1'b0;
            end
            flip_in_valid = 1'b0;
        end
    end

    // ---- commands ----------------------------------------------------------
    function automatic bit fields_in_range(input int m, input int th, input int xv, input int yv);
        return m inside {0, 1} && th inside {[0:65535]}
            && xv inside {[-32768:32767]} && yv inside {[-32768:32767]};
    endfunction

    task automatic drive_fields(input int m, input int th, input int xv, input int yv);
        mode  <= m[0];
        theta <= 16'(th);
        x     <= 16'(xv);
        y     <= 16'(yv);
    endtask

    // T: hold in_valid low for gap edges, then offer the request until it is
    // accepted.  in_valid stays high afterwards; the next command decides
    // whether the following edge sees another request.
    task automatic offer(input int m, input int th, input int xv, input int yv, input int gap);
        int waited;
        if (gap > 0) begin
            in_valid <= 1'b0;
            repeat (gap) tick();
        end
        in_valid <= 1'b1;
        drive_fields(m, th, xv, yv);
        waited = 0;
        do begin
            tick();
            waited++;
        end while (!accepted && waited < timeout_edges);
        if (!accepted) begin
            emit($sformatf("E request not accepted within %0d edges, abandoned at edge %0d",
                           timeout_edges, cycle - 1));
            in_valid <= 1'b0;
        end
    endtask

    // R (with_request = 0) and X (with_request = 1): n reset edges.
    task automatic reset_edges(input int n, input bit with_request);
        rst      <= 1'b1;
        in_valid <= with_request;
        repeat (n) tick();
        rst      <= 1'b0;
        in_valid <= 1'b0;
    endtask

    task automatic idle(input int n);
        in_valid <= 1'b0;
        repeat (n) tick();
    endtask

    task automatic drain();
        int waited = 0;
        in_valid <= 1'b0;
        while (outstanding > 0 && waited < timeout_edges) begin
            tick();
            waited++;
        end
        if (outstanding > 0)
            emit($sformatf("E drain timeout: %0d accepted transaction(s) outstanding after %0d edges",
                           outstanding, waited));
        emit($sformatf("D %0d", cycle - 1));
    endtask

    // Execute one command whose letter has been read; ok = 0 when its
    // arguments are missing or out of range.
    task automatic execute(input string op, output bit ok);
        int m, th, xv, yv, n;
        case (op)
            "T": begin
                ok = $fscanf(cmd_fd, "%d %d %d %d %d", m, th, xv, yv, n) == 5
                     && fields_in_range(m, th, xv, yv) && n >= 0;
                if (ok) offer(m, th, xv, yv, n);
            end
            "V": begin
                ok = $fscanf(cmd_fd, "%d %d %d %d %d", m, th, xv, yv, n) == 5
                     && fields_in_range(m, th, xv, yv) && n >= 1;
                if (ok) begin
                    in_valid <= 1'b1;
                    drive_fields(m, th, xv, yv);
                    repeat (n) tick();
                end
            end
            "X": begin
                ok = $fscanf(cmd_fd, "%d %d %d %d %d", m, th, xv, yv, n) == 5
                     && fields_in_range(m, th, xv, yv) && n >= 1;
                if (ok) begin
                    drive_fields(m, th, xv, yv);
                    reset_edges(n, 1'b1);
                end
            end
            "R": begin
                ok = $fscanf(cmd_fd, "%d", n) == 1 && n >= 1;
                if (ok) reset_edges(n, 1'b0);
            end
            "I": begin
                ok = $fscanf(cmd_fd, "%d", n) == 1 && n >= 0;
                if (ok) idle(n);
            end
            "D": begin
                ok = 1'b1;
                drain();
            end
            default: ok = 1'b0;
        endcase
    endtask

    initial begin : command_loop
        string cmd_path, rsp_path, vcd_path, op;
        bit    ok;
        int    probe_arg;

        if (!$value$plusargs("cmd=%s", cmd_path)) $fatal(1, "tb_park_core: +cmd=<path> is required");
        if (!$value$plusargs("rsp=%s", rsp_path)) $fatal(1, "tb_park_core: +rsp=<path> is required");
        if ($value$plusargs("timeout=%d", timeout_edges) && timeout_edges < 1)
            $fatal(1, "tb_park_core: +timeout must be at least 1 edge");
        if ($value$plusargs("probe=%d", probe_arg)) begin
            if (!(probe_arg inside {0, 1})) $fatal(1, "tb_park_core: +probe must be 0 or 1");
            if (probe_arg == 0) probe_ready = 1'b0;
        end

        // A pipe client holds both pipes open before the simulator starts, so
        // neither open waits for it (simulators differ in the order they open).
        cmd_fd = $fopen(cmd_path, "r");
        if (cmd_fd == 0) $fatal(1, "tb_park_core: cannot open command source %s", cmd_path);
        rsp_fd = $fopen(rsp_path, "w");
        if (rsp_fd == 0) $fatal(1, "tb_park_core: cannot open event sink %s", rsp_path);

        if ($value$plusargs("vcd=%s", vcd_path)) begin
            probe_ready = 1'b0;
            $dumpfile(vcd_path);
            $dumpvars(0, tb_park_core);
        end

        // Stop at Q, at the end of the stream, or at a malformed command, after
        // which the rest of the stream cannot be trusted to stay aligned.
        while ($fscanf(cmd_fd, "%s", op) == 1 && op != "Q") begin
            execute(op, ok);
            if (!ok) begin
                emit($sformatf("E malformed command '%s' after edge %0d", op, cycle - 1));
                break;
            end
        end

        $fclose(rsp_fd);
        $fclose(cmd_fd);
        $finish;
    end

endmodule : tb_park_core
`default_nettype wire
