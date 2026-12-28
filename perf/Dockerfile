FROM archlinux:base-devel

ARG RUNNER_UID
RUN pacman -Syu --noconfirm --needed \
      archlinux-keyring bubblewrap cairo dbus gdk-pixbuf2 git glm grim gtk4 \
      inotify-tools jq libglvnd libinput libxkbcommon mesa meson ninja pkgconf \
      python python-cairo python-dbus python-gobject quickshell rust shadow \
      vulkan-headers wayfire wayland wayland-protocols wlroots0.20 \
    && useradd --uid "$RUNNER_UID" --user-group --home-dir /var/lib/perf --create-home perf \
    && install -d -m 0700 -o perf -g perf /run/perf

ENV XDG_RUNTIME_DIR=/run/perf
USER perf
WORKDIR /work
