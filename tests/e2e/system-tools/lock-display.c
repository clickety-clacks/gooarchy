/* Receive lock frames on a single inherited Wayland connection. */
#include "session-lock.h"
#include <assert.h>
#include <stdio.h>
#include <unistd.h>
#include <wayland-server.h>

static struct wl_display *display;
static struct wl_resource *lock, *role, *pending;
static const int sizes[][2] = {{1280, 720}, {1279, 240}, {37, 97}, {1, 1}};
static size_t frame;
static uint32_t serial, acknowledged;

static void configure(void) {
    serial = wl_display_next_serial(display);
    ext_session_lock_surface_v1_send_configure(role, serial, sizes[frame][0], sizes[frame][1]);
}

static void attach(struct wl_client *c, struct wl_resource *s, struct wl_resource *buffer,
                   int32_t x, int32_t y) {
    assert(x == 0 && y == 0);
    pending = buffer;
}

static void damage(struct wl_client *c, struct wl_resource *s, int32_t x, int32_t y,
                   int32_t width, int32_t height) {}

static void commit(struct wl_client *c, struct wl_resource *s) {
    assert(frame < sizeof sizes / sizeof sizes[0] && pending && serial == acknowledged);
    int width = sizes[frame][0], height = sizes[frame][1];
    struct wl_shm_buffer *buffer = wl_shm_buffer_get(pending);
    assert(buffer && wl_shm_buffer_get_format(buffer) == WL_SHM_FORMAT_ARGB8888);
    assert(wl_shm_buffer_get_width(buffer) == width && wl_shm_buffer_get_height(buffer) == height);
    assert(wl_shm_buffer_get_stride(buffer) == width * 4);

    char name[64];
    snprintf(name, sizeof name, "%dx%d.argb", width, height);
    FILE *output = fopen(name, "wb");
    assert(output);
    wl_shm_buffer_begin_access(buffer);
    assert(fwrite(wl_shm_buffer_get_data(buffer), width * 4, height, output) == (size_t)height);
    wl_shm_buffer_end_access(buffer);
    assert(fclose(output) == 0);

    wl_buffer_send_release(pending);
    pending = NULL;
    if (++frame < sizeof sizes / sizeof sizes[0]) configure();
    else ext_session_lock_v1_send_finished(lock);
}

static const struct wl_surface_interface surface_impl = {
    .attach = attach, .damage = damage, .commit = commit,
};

static void create_surface(struct wl_client *c, struct wl_resource *r, uint32_t id) {
    struct wl_resource *s = wl_resource_create(c, &wl_surface_interface, wl_resource_get_version(r), id);
    wl_resource_set_implementation(s, &surface_impl, NULL, NULL);
}
static const struct wl_compositor_interface compositor_impl = {.create_surface = create_surface};

static void ack(struct wl_client *c, struct wl_resource *r, uint32_t value) {
    assert(value == serial);
    acknowledged = value;
}
static const struct ext_session_lock_surface_v1_interface role_impl = {.ack_configure = ack};

static void lock_output(struct wl_client *c, struct wl_resource *r, uint32_t id,
                        struct wl_resource *surface, struct wl_resource *output) {
    role = wl_resource_create(c, &ext_session_lock_surface_v1_interface, 1, id);
    wl_resource_set_implementation(role, &role_impl, NULL, NULL);
    configure();
}
static const struct ext_session_lock_v1_interface lock_impl = {.get_lock_surface = lock_output};

static void acquire(struct wl_client *c, struct wl_resource *r, uint32_t id) {
    lock = wl_resource_create(c, &ext_session_lock_v1_interface, 1, id);
    wl_resource_set_implementation(lock, &lock_impl, NULL, NULL);
}
static const struct ext_session_lock_manager_v1_interface manager_impl = {.lock = acquire};

static void bind_global(struct wl_client *c, void *data, uint32_t version, uint32_t id) {
    const struct wl_interface *interface = data;
    struct wl_resource *r = wl_resource_create(c, interface, version, id);
    const void *impl = NULL;
    if (interface == &wl_compositor_interface) impl = &compositor_impl;
    if (interface == &ext_session_lock_manager_v1_interface) impl = &manager_impl;
    wl_resource_set_implementation(r, impl, NULL, NULL);
}

static void disconnected(struct wl_listener *listener, void *data) {
    wl_display_terminate(display);
}

int main(void) {
    display = wl_display_create();
    assert(display && wl_display_init_shm(display) == 0);
    const struct wl_interface *globals[] = {&wl_compositor_interface, &wl_output_interface,
        &wl_seat_interface, &ext_session_lock_manager_v1_interface};
    for (size_t i = 0; i < sizeof globals / sizeof globals[0]; i++) {
        assert(wl_global_create(display, globals[i], 1, (void *)globals[i], bind_global));
    }
    struct wl_client *client = wl_client_create(display, STDIN_FILENO);
    assert(client);
    struct wl_listener listener = {.notify = disconnected};
    wl_client_add_destroy_listener(client, &listener);
    wl_display_run(display);
    assert(frame == sizeof sizes / sizeof sizes[0]);
    wl_display_destroy(display);
}
