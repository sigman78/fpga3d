// ULX3S clocks: one ECP5 PLL turns the 25 MHz oscillator into
//   clk_sys    100 MHz  system clock (host port, memory)
//   clk_shift  125 MHz  video serialiser, 5x the pixel clock
//   clk_pix     25 MHz  pixel clock
//   clk_sdram  100 MHz  same as clk_sys but later by SDRAM_PHASE_DEG; goes only
//                       to the SDRAM's clock pin
//
// Inside the PLL an oscillator (the VCO) runs at 500 MHz, locked to the input
// through the feedback divider, and each output is that divided by a whole
// number: 500/5, 500/4, 500/20, 500/5. 500 MHz is the one VCO frequency in the
// allowed 400-800 MHz range that gives all three rates exactly, which is why
// this file is written by hand: ecppll picks a VCO for its first output only.
//
// An output can be delayed in steps of one eighth of a VCO period, 0.25 ns:
// CPHASE counts whole VCO periods and FPHASE the eighths. Every output starts
// from CPHASE 2 (ecppll's convention for an undelayed output of this divider).
module pll_sys #(
    parameter int unsigned SDRAM_PHASE_DEG = 234  // multiples of 9 degrees (0.25 ns)
) (
    input  logic clk_25mhz,
    output logic clk_sys,
    output logic clk_shift,
    output logic clk_pix,
    output logic clk_sdram,
    output logic locked
);
    // One 100 MHz period is 40 eighths of a VCO period.
    localparam int unsigned STEPS  = (SDRAM_PHASE_DEG % 360) * 40 / 360;
    localparam int unsigned CPHASE = 2 + STEPS / 8;
    localparam int unsigned FPHASE = STEPS % 8;

    if (SDRAM_PHASE_DEG % 9 != 0) begin : g_check_phase
        $error("pll_sys: SDRAM_PHASE_DEG must be a multiple of 9");
    end

    /* verilator lint_off PINCONNECTEMPTY */
    (* FREQUENCY_PIN_CLKI="25" *)
    (* FREQUENCY_PIN_CLKOP="100" *)
    (* FREQUENCY_PIN_CLKOS="125" *)
    (* FREQUENCY_PIN_CLKOS2="25" *)
    (* FREQUENCY_PIN_CLKOS3="100" *)
    (* ICP_CURRENT="12" *) (* LPF_RESISTOR="8" *) (* MFG_ENABLE_FILTEROPAMP="1" *) (* MFG_GMCREF_SEL="2" *)
    EHXPLLL #(
        .PLLRST_ENA      ("DISABLED"),
        .INTFB_WAKE      ("DISABLED"),
        .STDBY_ENABLE    ("DISABLED"),
        .DPHASE_SOURCE   ("DISABLED"),
        .OUTDIVIDER_MUXA ("DIVA"),
        .OUTDIVIDER_MUXB ("DIVB"),
        .OUTDIVIDER_MUXC ("DIVC"),
        .OUTDIVIDER_MUXD ("DIVD"),
        .CLKI_DIV        (1),
        .CLKOP_ENABLE    ("ENABLED"),
        .CLKOP_DIV       (5),          // 100 MHz
        .CLKOP_CPHASE    (2),
        .CLKOP_FPHASE    (0),
        .CLKOS_ENABLE    ("ENABLED"),
        .CLKOS_DIV       (4),          // 125 MHz
        .CLKOS_CPHASE    (2),
        .CLKOS_FPHASE    (0),
        .CLKOS2_ENABLE   ("ENABLED"),
        .CLKOS2_DIV      (20),         // 25 MHz
        .CLKOS2_CPHASE   (2),
        .CLKOS2_FPHASE   (0),
        .CLKOS3_ENABLE   ("ENABLED"),
        .CLKOS3_DIV      (5),          // 100 MHz, delayed
        .CLKOS3_CPHASE   (CPHASE),
        .CLKOS3_FPHASE   (FPHASE),
        .FEEDBK_PATH     ("CLKOP"),
        .CLKFB_DIV       (4)           // 25 MHz x 4 = 100 MHz at CLKOP
    ) u_pll (
        .RST         (1'b0),
        .STDBY       (1'b0),
        .CLKI        (clk_25mhz),
        .CLKOP       (clk_sys),
        .CLKOS       (clk_shift),
        .CLKOS2      (clk_pix),
        .CLKOS3      (clk_sdram),
        .CLKFB       (clk_sys),
        .CLKINTFB    (),
        .PHASESEL0   (1'b0),
        .PHASESEL1   (1'b0),
        .PHASEDIR    (1'b1),
        .PHASESTEP   (1'b1),
        .PHASELOADREG(1'b1),
        .PLLWAKESYNC (1'b0),
        .ENCLKOP     (1'b0),
        .LOCK        (locked),
        .ENCLKOS     (),
        .ENCLKOS2    (),
        .ENCLKOS3    (),
        .INTLOCK     (),
        .REFCLK      ()
    );
    /* verilator lint_on PINCONNECTEMPTY */
endmodule
