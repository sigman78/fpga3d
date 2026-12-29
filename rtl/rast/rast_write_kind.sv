// What a write to one of the rasteriser's registers has to wait for, from the
// register's address (rtl/rast/rast_regs.sv says at the top what the three are):
//
//   0   everything before it: the state, RAST_CTRL, and addresses that are no register
//   1   triangle setup:       RAST_PARAM, RAST_PRIM, RAST_INDEX
//   2   the vertex buffer:    RAST_VTX_ADDR, RAST_VTX_DATA
//
// A module of its own because it is used a clock before the write gets to
// the rasteriser: where the address goes into the bus's register
// (rtl/vgafpga_core.sv), so that the kind comes out of flip-flops beside it.
// Worked out from the address in the clock of the write, it was in front of
// "is this write taken?", and with that in the design's slowest path in six
// of eight placements, two of which did not meet the clock.
module rast_write_kind (
    input  logic [7:0] addr,
    output logic [1:0] kind
);
    always_comb begin
        unique case (addr)
            8'h10, 8'h4C, 8'h50: kind = 2'd1;
            8'h44, 8'h48:        kind = 2'd2;
            default:             kind = 2'd0;
        endcase
    end
endmodule
