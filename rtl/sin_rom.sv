`default_nettype none
// sin_rom -- quarter-wave sine table, one read address, combinational.
//
// Latency 0 (no registers; the read register is stage L1 in trig_lut).
//
//   addr k in 0 .. 2^LUT_BITS  -->  data = round(sin(pi*k / 2^(LUT_BITS+1)) * 2^16)
//
// The contents are the generated case-statement functions in park_const_pkg,
// one per supported LUT_BITS; this wrapper only selects the right one.
// LUT_BITS outside 6..10 instantiates a module that does not exist, whose
// name states the constraint: VCS and Xcelium stop at elaboration, Design
// Compiler elaborates a black box and stops at link.
module sin_rom
    import park_pkg::*;
#(
    parameter int LUT_BITS = 8
) (
    input  wire  [LUT_BITS:0] addr,
    output logic [ROMW-1:0]   data
);

    case (LUT_BITS)
        6:  begin : g_m6   assign data = park_const_pkg::sin_rom_m6(addr);  end
        7:  begin : g_m7   assign data = park_const_pkg::sin_rom_m7(addr);  end
        8:  begin : g_m8   assign data = park_const_pkg::sin_rom_m8(addr);  end
        9:  begin : g_m9   assign data = park_const_pkg::sin_rom_m9(addr);  end
        10: begin : g_m10  assign data = park_const_pkg::sin_rom_m10(addr); end
        default: begin : g_unsupported
            sin_rom_LUT_BITS_must_be_6_to_10 u_unsupported_parameter ();
        end
    endcase

endmodule : sin_rom
`default_nettype wire
