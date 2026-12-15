// Observe successful buffer commits on the single headless output.
#define _GNU_SOURCE
#define WLR_USE_UNSTABLE
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#include <wlr/types/wlr_output.h>

static int trace_fd = -1;
static bool (*commit_state)(struct wlr_output *, const struct wlr_output_state *);

__attribute__((constructor))
static void open_trace(void)
{
    const char *state = getenv("SCOTTLAND_TEST_STATE");
    if (!state || strcmp(program_invocation_short_name, "wayfire") != 0)
        return;
    // SCOTTLAND_TEST_PRELOAD applies to the compositor only, including when it starts clients.
    unsetenv("LD_PRELOAD");
    int directory = open(state, O_RDONLY | O_DIRECTORY | O_CLOEXEC);
    if (directory >= 0) {
        trace_fd = openat(directory, "buffer-commits", O_WRONLY | O_CREAT | O_CLOEXEC, 0600);
        close(directory);
    }
}

bool wlr_output_commit_state(struct wlr_output *output, const struct wlr_output_state *state)
{
    if (!commit_state)
        commit_state = dlsym(RTLD_NEXT, "wlr_output_commit_state");
    bool has_buffer = state->committed & WLR_OUTPUT_STATE_BUFFER;
    bool ok = commit_state(output, state);
    if (ok && has_buffer && trace_fd >= 0) {
        struct timespec now;
        clock_gettime(CLOCK_MONOTONIC, &now);
        uint64_t ns = (uint64_t)now.tv_sec * 1000000000 + now.tv_nsec;
        (void)write(trace_fd, &ns, sizeof(ns));
    }
    return ok;
}
