// What the launcher and its SDL 3 video driver (SDL_amethystvideo.c, part of libSDL3.dylib) say to
// each other. Plain C without any SDL or iOS type, because both sides include it.

#pragma once

#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define AMETHYST_SDL_VERSION 1

typedef enum {
    AMETHYST_SDL_KEY,             // code (SDL_Scancode), down
    AMETHYST_SDL_TEXT,            // text, one character
    AMETHYST_SDL_MOTION,          // x and y in pixels of the surface
    AMETHYST_SDL_RELATIVE_MOTION, // x and y
    AMETHYST_SDL_BUTTON,          // code (SDL_BUTTON_*), down
    AMETHYST_SDL_SCROLL,          // x and y, positive y is away from the player
    AMETHYST_SDL_SURFACE_CHANGED, // the size or the refresh rate of the surface
} AmethystSDLEventType;

typedef struct {
    AmethystSDLEventType type;
    int code;
    bool down;
    float x, y;
    char text[8]; // UTF-8
} AmethystSDLEvent;

// The launcher implements these. SDL calls them on the thread of the game.
typedef struct {
    int version; // AMETHYST_SDL_VERSION

    void (*getSurfaceSize)(int *width, int *height);
    float (*getRefreshRate)(void);
    void (*setRelativeMouse)(bool relative);

    bool (*openURL)(const char *url);
    void (*setClipboardText)(const char *text);
    char *(*getClipboardText)(void); // to be freed by the caller, or NULL
    bool (*hasClipboardText)(void);
    // Waits for the answer and returns the index of the button, or -1
    int (*showMessageBox)(const char *title, const char *message, const char *const *buttons, int buttonCount);

    bool (*glLoad)(void);
    void *(*glGetProcAddress)(const char *name);
    void *(*glCreateContext)(void *share); // makes it current, too
    bool (*glMakeCurrent)(void *context);
    void (*glDestroyContext)(void *context);
    void (*glSetSwapInterval)(int interval);
    void (*glSwapBuffers)(void);

    const char *(*vulkanLibraryPath)(void);
    // Name of the instance extension that createVulkanSurface() needs, or NULL to keep the game from
    // using Vulkan. It then goes on with OpenGL.
    const char *(*vulkanSurfaceExtension)(void);
    // Returns a VkResult
    int (*createVulkanSurface)(void *instance, void *vkGetInstanceProcAddr, const void *allocator, uint64_t *surface);
} AmethystSDLHost;

// Exported by libSDL3.dylib. setHost() comes first and only once, the others may then be called on any
// thread at any time.
#define AMETHYST_SDL_SET_HOST "AmethystSDL_SetHost"
#define AMETHYST_SDL_PUSH_EVENT "AmethystSDL_PushEvent"
#define AMETHYST_SDL_PREPARE_TO_LEAVE "AmethystSDL_PrepareToLeave"
#define AMETHYST_SDL_SET_ACTIVE "AmethystSDL_SetActive"
typedef bool (*AmethystSDL_SetHost_t)(const AmethystSDLHost *host);
typedef void (*AmethystSDL_PushEvent_t)(const AmethystSDLEvent *event);
// The app may be about to leave the screen, setActive() says how it went on
typedef void (*AmethystSDL_PrepareToLeave_t)(void);
// The game stands still while it is not active. Waits up to timeout milliseconds for that and returns
// whether it has been successful.
typedef bool (*AmethystSDL_SetActive_t)(bool active, int timeout);

#ifdef __cplusplus
}
#endif
