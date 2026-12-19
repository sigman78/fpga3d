// Live view of the simulated video output (sim/verilator/top_sim.sv).
//
// Behaves like a monitor: it never sees the design's x/y counters. It rebuilds
// the picture from de, hsync, vsync and the RGB lines alone, and reports any
// line or frame that is not the size it expects.
//
//   sim_video                  open a window, run until closed (Esc or Q)
//   sim_video --frames N       stop after N frames
//   sim_video --headless       no window; needs --frames
//   sim_video --dump out.ppm   write the last complete frame as a PPM image
//
// Built with -DHAVE_SDL for the window; without it only --headless works.

#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <memory>
#include <vector>

#ifdef HAVE_SDL
#include <SDL.h>
#endif

#include "Vtop_sim.h"
#include "verilated.h"

static const int W = 640, H = 480;
using Frame = std::vector<uint32_t>;  // 0xAARRGGBB per pixel, row by row

// The window, kept behind three calls so the simulation loop below reads the
// same with and without SDL.
#ifdef HAVE_SDL
struct Window {
    SDL_Window* window = nullptr;
    SDL_Renderer* renderer = nullptr;
    SDL_Texture* texture = nullptr;
    uint64_t last_present = 0, last_title = 0;
    long frames_at_title = 0;

    bool open() {
        if (SDL_Init(SDL_INIT_VIDEO) != 0) return fail("SDL_Init");
        window = SDL_CreateWindow("vgafpga sim", SDL_WINDOWPOS_CENTERED, SDL_WINDOWPOS_CENTERED,
                                  W, H, SDL_WINDOW_RESIZABLE);
        if (!window) return fail("SDL_CreateWindow");
        renderer = SDL_CreateRenderer(window, -1, 0);
        if (!renderer) return fail("SDL_CreateRenderer");
        texture = SDL_CreateTexture(renderer, SDL_PIXELFORMAT_ARGB8888,
                                    SDL_TEXTUREACCESS_STREAMING, W, H);
        if (!texture) return fail("SDL_CreateTexture");
        SDL_RenderSetLogicalSize(renderer, W, H);  // keep 4:3 when resized
        return true;
    }

    // Called once per simulated frame. Returns false when the user quits.
    bool show(const Frame& frame, long frames) {
        bool keep_running = true;
        SDL_Event ev;
        while (SDL_PollEvent(&ev)) {
            if (ev.type == SDL_QUIT) keep_running = false;
            if (ev.type == SDL_KEYDOWN &&
                (ev.key.keysym.sym == SDLK_ESCAPE || ev.key.keysym.sym == SDLK_q))
                keep_running = false;
        }
        // The simulation runs flat out; the window is refreshed at most 60
        // times a second and the title shows the simulated frame rate.
        const uint64_t now = SDL_GetTicks64();
        if (now - last_present >= 16) {
            SDL_UpdateTexture(texture, nullptr, frame.data(), W * 4);
            SDL_RenderClear(renderer);
            SDL_RenderCopy(renderer, texture, nullptr, nullptr);
            SDL_RenderPresent(renderer);
            last_present = now;
        }
        if (now - last_title >= 1000) {
            const double fps = (frames - frames_at_title) * 1000.0 / double(now - last_title);
            char title[96];
            std::snprintf(title, sizeof title, "vgafpga sim - %.0f fps (%.1fx real time)", fps,
                          fps / 60.0);
            SDL_SetWindowTitle(window, title);
            last_title = now;
            frames_at_title = frames;
        }
        return keep_running;
    }

    void close() {
        if (texture) SDL_DestroyTexture(texture);
        if (renderer) SDL_DestroyRenderer(renderer);
        if (window) SDL_DestroyWindow(window);
        SDL_Quit();
    }

    static bool fail(const char* what) {
        std::fprintf(stderr, "%s: %s\n", what, SDL_GetError());
        return false;
    }
};
#else
struct Window {
    bool open() {
        std::fprintf(stderr, "built without SDL2: run with --headless --frames N\n");
        return false;
    }
    bool show(const Frame&, long) { return true; }
    void close() {}
};
#endif

static bool write_ppm(const char* path, const Frame& frame) {
    FILE* f = std::fopen(path, "wb");
    if (!f) return false;
    std::fprintf(f, "P6\n%d %d\n255\n", W, H);
    for (uint32_t p : frame) {
        const unsigned char rgb[3] = {(unsigned char)(p >> 16), (unsigned char)(p >> 8),
                                      (unsigned char)p};
        std::fwrite(rgb, 1, 3, f);
    }
    return std::fclose(f) == 0;
}

int main(int argc, char** argv) {
    long max_frames = -1;
    bool headless = false;
    const char* dump_path = nullptr;
    for (int i = 1; i < argc; i++) {
        if (!std::strcmp(argv[i], "--frames") && i + 1 < argc) {
            max_frames = std::atol(argv[++i]);
        } else if (!std::strcmp(argv[i], "--headless")) {
            headless = true;
        } else if (!std::strcmp(argv[i], "--dump") && i + 1 < argc) {
            dump_path = argv[++i];
        } else {
            std::fprintf(stderr, "usage: %s [--frames N] [--headless] [--dump out.ppm]\n", argv[0]);
            return 2;
        }
    }
    if (headless && max_frames < 0) {
        std::fprintf(stderr, "--headless needs --frames N\n");
        return 2;
    }

    Window win;
    if (!headless && !win.open()) return 1;

    auto ctx = std::make_unique<VerilatedContext>();
    auto dut = std::make_unique<Vtop_sim>(ctx.get());

    auto tick = [&] {
        dut->clk = 1; dut->eval();
        dut->clk = 0; dut->eval();
    };

    dut->clk = 0;
    dut->rst = 1;
    for (int i = 0; i < 4; i++) tick();
    dut->rst = 0;
    dut->eval();

    Frame fb(W * H, 0xFF202020);  // picture being received
    Frame last(W * H, 0);         // last complete frame
    int px = 0, py = 0;           // where the next pixel goes
    bool prev_de = false, prev_vs = false;
    long frames = 0, bad_lines = 0, bad_frames = 0, stray_pixels = 0;

    bool running = true;
    while (running) {
        // Sample what a register clocked by this edge would capture, then clock.
        const bool de = dut->de, vs = dut->vsync;
        if (de) {
            if (px < W && py < H) {
                fb[py * W + px] = 0xFF000000u | (uint32_t(dut->r) << 16) |
                                  (uint32_t(dut->g) << 8) | uint32_t(dut->b);
            } else {
                stray_pixels++;
            }
            px++;
        }
        if (prev_de && !de) {  // end of an active line
            if (px != W) bad_lines++;
            px = 0;
            py++;
        }
        if (vs && !prev_vs) {  // start of vertical sync: the frame is complete
            if (py != H) bad_frames++;
            py = 0;
            last = fb;
            frames++;
            if (!headless && !win.show(last, frames)) running = false;
            if (max_frames >= 0 && frames >= max_frames) running = false;
        }
        prev_de = de;
        prev_vs = vs;
        tick();
    }

    dut->final();
    if (!headless) win.close();

    if (dump_path && frames > 0 && !write_ppm(dump_path, last)) {
        std::fprintf(stderr, "cannot write %s\n", dump_path);
        return 1;
    }

    const bool ok = bad_lines == 0 && bad_frames == 0 && stray_pixels == 0;
    std::printf("sim_video: %ld frames, %ld bad lines, %ld bad frames, %ld stray pixels: %s\n",
                frames, bad_lines, bad_frames, stray_pixels, ok ? "PASS" : "FAIL");
    return ok ? EXIT_SUCCESS : EXIT_FAILURE;
}
