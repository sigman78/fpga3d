// Verilator C++ testbench for rtl/blinky.sv (built with -GWIDTH=12).
// Self-checking; pass +trace to write build/sim/blinky/blinky.fst for GTKWave.
#include <cstdio>
#include <cstdlib>
#include <memory>

#include "Vblinky.h"
#include "verilated.h"
#include "verilated_fst_c.h"

static const unsigned WIDTH = 12;  // must match -GWIDTH in the Makefile

int main(int argc, char** argv) {
    auto ctx = std::make_unique<VerilatedContext>();
    ctx->commandArgs(argc, argv);
    auto dut = std::make_unique<Vblinky>(ctx.get());

    std::unique_ptr<VerilatedFstC> trace;
    if (ctx->commandArgsPlusMatch("trace")[0] != '\0') {
        ctx->traceEverOn(true);
        trace = std::make_unique<VerilatedFstC>();
        dut->trace(trace.get(), 99);
        trace->open("build/sim/blinky/blinky.fst");
    }

    // One call = one full clock period (rising edge, then falling edge).
    auto tick = [&] {
        dut->clk = 1; dut->eval(); if (trace) trace->dump(ctx->time()); ctx->timeInc(20);
        dut->clk = 0; dut->eval(); if (trace) trace->dump(ctx->time()); ctx->timeInc(20);
    };

    dut->clk = 0;
    dut->rst = 1;
    tick();
    tick();
    dut->rst = 0;

    int errors = 0;
    for (unsigned n = 1; n <= 3 * (1u << WIDTH); n++) {
        tick();
        unsigned expect = (n >> (WIDTH - 8)) & 0xFF;
        if (dut->led != expect) {
            if (errors++ < 10)
                std::printf("cycle %u: led=0x%02x expected 0x%02x\n", n, dut->led, expect);
        }
    }

    dut->final();
    if (trace) trace->close();
    std::printf("tb_blinky: %s\n", errors ? "FAIL" : "PASS");
    return errors ? EXIT_FAILURE : EXIT_SUCCESS;
}
