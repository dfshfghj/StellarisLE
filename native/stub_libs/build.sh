#!/usr/bin/env bash
# Build minimal ELF dependency stubs for full headless mode.
# The real game binary has DT_NEEDED libX11.so.6 and libGL.so.1; loading these
# stubs satisfies the dynamic loader without pulling Mesa/libGLX/libxcb/X11.
# Actual calls in headless mode are intercepted by lible_obs.so (LD_PRELOAD).
set -e
cd "$(dirname "$0")"
gcc -shared -fPIC -nostdlib -Wl,-soname,libGL.so.1 -o libGL.so.1 stub_gl.S
gcc -shared -fPIC -nostdlib -Wl,-soname,libX11.so.6 -o libX11.so.6 stub_x11.S
ls -l libGL.so.1 libX11.so.6