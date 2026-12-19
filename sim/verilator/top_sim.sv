// Simulation top level: the video chain the board will run, ending in plain
// RGB instead of a TMDS serialiser. Driven by sim/verilator/main_sdl.cpp.
module top_sim (
    input  logic       clk,   // pixel clock
    input  logic       rst,
    output logic [7:0] r,
    output logic [7:0] g,
    output logic [7:0] b,
    output logic       de,
    output logic       hsync,
    output logic       vsync
);
    logic [9:0] x, y;

    // `.name` connects a port to the signal of the same name.
    video_timing u_timing (.clk, .rst, .x, .y, .de, .hsync, .vsync);
    test_pattern u_pattern (.x, .y, .de, .r, .g, .b);
endmodule
