// Draws frames kept by sim/replay/capture.py on the rasteriser's RTL, at the sizes it has on the board, and
// says how many clocks each took and what was written: the same digest for two designs means that they
// wrote the same pixels in the same order. See `make replay`.
//
//   replay FILE [--link CLOCKS] [--csv]
//
// Each frame is drawn by a rasteriser of its own, fresh from reset (so with an empty texture cache), as many
// side by side as the machine has processors. In front of it are the real host bridge and the core's bus registers
// (replay_top.sv). What is played around them, more simply than it is:
//   the link   the frame's writes as the bytes that sw/host/hostlink.py makes of them. --link: clocks a byte takes
//              (6.5 for the FT232H's 12.9 MB/s), with 34 KB of FIFO, which begins to fill at the frame's first
//              write; 0: everything is there from the start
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
#include "Vreplay_top.h"
#include "verilated.h"

static const int READ_CLOCKS = 22, CLOCK_KHZ = 83333;
static const size_t FIFO_BYTES = 34 * 1024;

struct Write { uint8_t addr, block; uint32_t value; };
struct Result { uint64_t clocks, busy, bytes, written, digest; uint32_t counters[6]; };
static const char *const COUNTERS = "triangles,pixels,passed,fetched,busy_counted,cache";   // RAST_TRIANGLES and on

// The commands of host_bridge.sv for these writes: a block for words in a row to one register.
static std::vector<uint8_t> commands(const std::vector<Write> &writes) {
    std::vector<uint8_t> bytes;
    auto put = [&](uint32_t value, int count) { for (; count--; value >>= 8) bytes.push_back(uint8_t(value)); };
    for (size_t i = 0; i < writes.size();) {
        if (!writes[i].block) {
            put('W', 1); put(0x0500 | writes[i].addr, 2); put(writes[i].value, 4);
            i++;
            continue;
        }
        size_t end = i;
        while (end < writes.size() && writes[end].block && writes[end].addr == writes[i].addr && end - i < 65536) end++;
        put('w', 1); put(0x0500 | writes[i].addr, 2); put(uint32_t(end - i - 1), 2);
        for (; i < end; i++) put(writes[i].value, 2);
    }
    return bytes;
}

static uint16_t made_up(uint32_t x) {
    x ^= x >> 16; x *= 0x7feb352d; x ^= x >> 15; x *= 0x846ca68b; x ^= x >> 16;
    return uint16_t(x);
}

static Result draw(const std::vector<Write> &writes, double link) {
    VerilatedContext context;
    auto top = std::make_unique<Vreplay_top>(&context);
    std::unique_ptr<uint16_t, decltype(&free)> memory((uint16_t *)calloc(1 << 24, 2), free);   // (less what is made up)
    std::deque<std::pair<uint64_t, uint16_t>> answers;
    uint64_t now = 0, digest = 0xcbf29ce484222325ull, written = 0;
    top->clk = 0; top->rst = 1; top->in_valid = 0; top->in_data = 0;
    top->req_ready = 1; top->rsp_valid = 0; top->rsp_rdata = 0;

    std::vector<uint8_t> replies;

    // One clock: the inputs are as they were set; returns whether the bridge took the byte.
    auto clock = [&]() {
        top->rsp_valid = !answers.empty() && answers.front().first <= now;
        top->rsp_rdata = top->rsp_valid ? answers.front().second : 0;
        if (top->rsp_valid) answers.pop_front();
        top->clk = 0; top->eval();
        bool taken = top->in_valid && top->in_ready;
        if (top->out_valid) replies.push_back(top->out_data);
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
    auto idle = [&]() { return top->idle && !top->busy && answers.empty(); };
    auto send = [&](const std::vector<uint8_t> &bytes) {                       // all at once, and wait for the end of it
        for (size_t at = 0; at < bytes.size();) { top->in_valid = 1; top->in_data = bytes[at]; if (clock()) at++; }
        top->in_valid = 0;
        for (int quiet = 0; quiet < 16; quiet = idle() ? quiet + 1 : 0) clock();
    };
    send(commands({{0x00, 0, 4}}));                                            // the counters to 0 (the cache has emptied itself)

    const std::vector<uint8_t> bytes = commands(writes);
    uint64_t begin = now, busy = 0;
    size_t there = link > 0 ? 0 : bytes.size(), at = 0;                        // how many have come off the link; and gone into the bridge
    double next = double(begin) + link;                                        // when the next one does
    while (at < bytes.size() || !idle()) {
        while (there < bytes.size() && double(now) >= next) {
            if (there - at >= FIFO_BYTES) { next = double(now) + 1; break; }
            there++;
            next += link;
        }
        top->in_valid = at < there;
        top->in_data = at < there ? bytes[at] : 0;
        busy += top->busy;
        if (clock()) at++;
    }
    top->in_valid = 0;
    Result result = {now - begin, busy, bytes.size(), written, digest, {}};
    replies.clear();
    for (uint8_t n = 0; n < 6; n++) send({'R', uint8_t(0x24 + 4 * n), 0x05});
    if (replies.size() != 24) { fprintf(stderr, "%zu bytes of counters, not 24\n", replies.size()); exit(1); }
    for (int n = 0; n < 24; n++) result.counters[n / 4] |= uint32_t(replies[n]) << 8 * (n % 4);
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
    if (csv) printf("frame,clocks,busy,bytes,written,digest,%s\n", COUNTERS);
    for (size_t k = 0; k < results.size(); k++) {
        const Result &r = results[k];
        if (csv) {
            printf("%zu,%llu,%llu,%llu,%llu,%016llx", k, (unsigned long long)r.clocks, (unsigned long long)r.busy, (unsigned long long)r.bytes, (unsigned long long)r.written, (unsigned long long)r.digest);
            for (uint32_t number : r.counters) printf(",%u", number);
            printf("\n");
        }
        clocks += r.clocks; busy += r.busy; written += r.written; digest = digest * 31 + r.digest;
        if (r.clocks > most) most = r.clocks;
    }
    if (csv) return 0;
    double each = double(results.size()) * CLOCK_KHZ;
    printf("%zu frames: %.2f ms each in the mean (%.2f busy), the longest %.2f; %llu pixels written, digest %016llx\n", results.size(),
           clocks / each, busy / each, double(most) / CLOCK_KHZ, (unsigned long long)written, (unsigned long long)digest);
    return 0;
}
