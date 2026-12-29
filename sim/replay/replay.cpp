// Draws frames kept by sim/replay/capture.py on the rasteriser's RTL, at the sizes it has on the board, and
// says how many clocks each took and what was written: the same digest for two designs means that they
// wrote the same pixels in the same order. See `make replay`.
//
//   replay FILE [--link CLOCKS] [--csv]
//
// Each frame is drawn by a rasteriser of its own, fresh from reset (so with an empty texture cache), as many
// side by side as the machine has processors. What is played around it, more simply than it is:
//   the host   a write is offered as soon as its bytes are there and the bridge has read them (2 bytes for a word of
//              a block, 7 else; a clock each, and 4 for the bus). --link: clocks a byte takes on the link (6.5 for
//              the FT232H's 12.9 MB/s), with 34 KB of FIFO, which begins to fill at the frame's first write;
//              0: everything is there from the start
//   the memory takes a request in every clock and answers a read READ_CLOCKS later (chosen so that a block costs the 92
//              clocks measured on the board). It holds made-up words, the same every time, and keeps what is written
#include <atomic>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <deque>
#include <memory>
#include <thread>
#include <vector>
#include "Vrasteriser.h"
#include "verilated.h"

static const int READ_CLOCKS = 22, FIFO_BYTES = 34 * 1024, CLOCK_KHZ = 83333;

struct Write { uint8_t addr, block; uint32_t value; };
struct Result { uint64_t clocks, busy, written, digest; uint32_t counters[6]; };
static const char *const COUNTERS = "triangles,pixels,passed,fetched,busy_counted,cache";   // RAST_TRIANGLES and on

// As rtl/rast/rast_write_kind.sv has it.
static int kind(uint8_t addr) { return addr == 0x10 || addr == 0x4C || addr == 0x50 ? 1 : addr == 0x44 || addr == 0x48 ? 2 : 0; }

static uint16_t made_up(uint32_t x) {
    x ^= x >> 16; x *= 0x7feb352d; x ^= x >> 15; x *= 0x846ca68b; x ^= x >> 16;
    return uint16_t(x);
}

static Result draw(const std::vector<Write> &writes, double link) {
    VerilatedContext context;
    auto top = std::make_unique<Vrasteriser>(&context);
    std::unique_ptr<uint16_t, decltype(&free)> memory((uint16_t *)calloc(1 << 24, 2), free);   // (less what is made up)
    std::deque<std::pair<uint64_t, uint16_t>> answers;
    uint64_t now = 0, digest = 0xcbf29ce484222325ull, written = 0;
    top->clk = 0; top->rst = 1; top->bus_valid = 0; top->bus_write = 1; top->bus_addr = 0; top->bus_kind = 0; top->bus_wdata = 0;
    top->req_ready = 1; top->rsp_valid = 0; top->rsp_rdata = 0;

    // One clock: the inputs are as they were set; returns whether the bus took what is on it.
    auto clock = [&]() {
        top->rsp_valid = !answers.empty() && answers.front().first <= now;
        top->rsp_rdata = top->rsp_valid ? answers.front().second : 0;
        if (top->rsp_valid) answers.pop_front();
        top->clk = 0; top->eval();
        bool taken = top->bus_valid && top->bus_ready;
        if (top->req_valid && !top->rst) {
            uint32_t at = top->req_addr & 0xFFFFFF;
            if (top->req_write) {
                memory.get()[at] = top->req_wdata ^ made_up(at);
                digest = (digest ^ (uint64_t(at) << 16 | top->req_wdata)) * 0x100000001b3ull;
                written++;
            } else {
                answers.emplace_back(now + READ_CLOCKS, memory.get()[at] ^ made_up(at));
            }
        }
        top->clk = 1; top->eval();
        now++;
        return taken;
    };

    for (int i = 0; i < 10; i++) clock();
    top->rst = 0;
    for (int i = 0; i < 4; i++) clock();
    while (top->busy) clock();
    top->bus_valid = 1; top->bus_wdata = 4; clock(); top->bus_valid = 0;       // the counters to 0 (the cache has emptied itself)
    for (int i = 0; i < 4; i++) clock();

    uint64_t begin = now, busy = 0;
    double arrived = double(begin);        // when the last byte so far came off the link
    std::deque<double> there;              // when each write that the FIFO has or is about to get is whole
    size_t asked = 0, held = 0;
    auto fill = [&]() {
        for (; asked < writes.size(); asked++) {
            int bytes = writes[asked].block ? 2 : 7;
            if (link > 0 && held + bytes > size_t(FIFO_BYTES)) { if (arrived < double(now)) arrived = double(now); break; }
            arrived += bytes * link;
            there.push_back(arrived);
            held += bytes;
        }
    };
    fill();
    for (const Write &w : writes) {
        int bytes = w.block ? 2 : 7;
        uint64_t from = uint64_t(there.front());
        from = (from < now ? now : from) + bytes + 4;
        while (now < from) { busy += top->busy; clock(); }
        top->bus_valid = 1; top->bus_addr = w.addr; top->bus_kind = kind(w.addr); top->bus_wdata = w.value;
        for (;;) { busy += top->busy; if (clock()) break; }
        top->bus_valid = 0;
        held -= bytes;
        there.pop_front();
        fill();
    }
    while (top->busy || !answers.empty()) { busy += top->busy; clock(); }
    Result result = {now - begin, busy, written, digest, {}};
    top->bus_valid = 1; top->bus_write = 0;
    for (int n = 0; n < 6; n++) { top->bus_addr = 0x24 + 4 * n; top->eval(); result.counters[n] = top->bus_rdata; clock(); }
    top->final();
    return result;
}

int main(int argc, char **argv) {
    const char *path = nullptr;
    double link = 0;
    bool csv = false;
    for (int i = 1; i < argc; i++) {
        if (!strcmp(argv[i], "--link") && i + 1 < argc) link = atof(argv[++i]);
        else if (!strcmp(argv[i], "--csv")) csv = true;
        else path = argv[i];
    }
    FILE *file = path ? fopen(path, "rb") : nullptr;
    if (!file) { fprintf(stderr, "replay FILE [--link CLOCKS] [--csv]\n"); return 2; }

    std::vector<std::vector<Write>> frames;
    uint32_t count;
    while (fread(&count, 4, 1, file) == 1) {
        std::vector<Write> writes(count);
        for (auto &w : writes) {
            uint8_t raw[6];
            if (fread(raw, 1, 6, file) != 6) { fprintf(stderr, "the file ends within a frame\n"); return 2; }
            w.addr = raw[0]; w.block = raw[1]; memcpy(&w.value, raw + 2, 4);
        }
        frames.push_back(std::move(writes));
    }
    if (frames.empty()) { fprintf(stderr, "no frames\n"); return 2; }

    std::vector<Result> results(frames.size());
    std::atomic<size_t> next{0};
    std::vector<std::thread> workers;
    unsigned side_by_side = std::max(1u, std::thread::hardware_concurrency());
    for (unsigned n = 0; n < side_by_side && n < frames.size(); n++)
        workers.emplace_back([&]() { for (size_t k; (k = next++) < frames.size();) results[k] = draw(frames[k], link); });
    for (auto &worker : workers) worker.join();

    uint64_t clocks = 0, busy = 0, most = 0, written = 0, digest = 0;
    if (csv) printf("frame,clocks,busy,written,digest,%s\n", COUNTERS);
    for (size_t k = 0; k < results.size(); k++) {
        const Result &r = results[k];
        if (csv) {
            printf("%zu,%llu,%llu,%llu,%016llx", k, (unsigned long long)r.clocks, (unsigned long long)r.busy, (unsigned long long)r.written, (unsigned long long)r.digest);
            for (uint32_t number : r.counters) printf(",%u", number);
            printf("\n");
        }
        clocks += r.clocks; busy += r.busy; written += r.written; digest = digest * 31 + r.digest;
        if (r.clocks > most) most = r.clocks;
    }
    double each = double(results.size()) * CLOCK_KHZ;
    printf("%zu frames: %.2f ms each in the mean (%.2f busy), the longest %.2f; %llu pixels written, digest %016llx\n", results.size(),
           clocks / each, busy / each, double(most) / CLOCK_KHZ, (unsigned long long)written, (unsigned long long)digest);
    return 0;
}
