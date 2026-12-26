# SDL 3 inside the launcher

Minecraft 26.3 replaced GLFW with SDL 3. The UIKit driver of SDL wants to own the app: it creates windows,
runs the event loop and has to be called on the main thread. In Amethyst the launcher owns the app and the
game runs on a thread of its own, so SDL gets another video driver here.

| File | |
| --- | --- |
| `SDL_amethystvideo.c` | The video driver. Compiled into `libSDL3.dylib`, no iOS code in it. |
| `amethyst_sdl.h` | The interface between the driver and the launcher. |
| `sdl3.patch` | Makes the build of SDL use this driver in place of the UIKit one. |
| `../sdl_bridge.m` | The launcher side: surface, input, clipboard, OpenGL and Vulkan. |

`scripts/build_sdl3.sh` downloads SDL 3.4.14, applies the patch and builds it. The result is an altered
version of SDL. Please report problems with it here and not to the SDL project.

`tests/sdl3` runs the real game on Linux with this driver and a small stand-in for the launcher.

## Controllers

`libSDL3-controllers.dylib` is a second SDL without windows and sound. The mod Controlify reads controllers through it, in all
versions of Minecraft. `scripts/build_controller_sdl.sh` builds it with `controllers.patch` from the commit that the Java
classes in Controlify belong to, `JavaLauncher.m` passes its path to the mod. A later version of Controlify may need another
commit (`sdl_natives` in its `gradle/libs.versions.toml`).

The launcher turns controllers into a mouse and keyboard itself unless "Use the controller as a mouse" is off.
