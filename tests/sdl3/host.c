// Stand-in for the launcher (Natives/sdl_bridge.m) on Linux, loaded into the JVM with -agentpath. It has
// no window: OpenGL draws into a pbuffer and Vulkan into a headless surface. run.py sends the input through
// a pipe, one command per line.

#define _GNU_SOURCE
#include <dlfcn.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include <EGL/egl.h>
#include <EGL/eglext.h>
#include <vulkan/vulkan.h>

#include "../../Natives/sdl3/amethyst_sdl.h"

static AmethystSDL_PushEvent_t pushEvent;
static AmethystSDL_PrepareToLeave_t prepareToLeave;
static AmethystSDL_SetActive_t setActive;
static int surfaceWidth = 1280, surfaceHeight = 720;
static bool allowVulkan;
static char *clipboard;

#define LOG(...) (printf("[host] " __VA_ARGS__), putchar('\n'), fflush(stdout))

static void getSurfaceSize(int *width, int *height) {
    *width = surfaceWidth;
    *height = surfaceHeight;
}

static float getRefreshRate(void) {
    return 60;
}

static void setRelativeMouse(bool relative) {
    LOG("relative mouse %d", relative);
}

static bool openURL(const char *url) {
    LOG("open %s", url);
    return true;
}

static void setClipboardText(const char *text) {
    LOG("clipboard %s", text);
    free(clipboard);
    clipboard = strdup(text);
}

static char *getClipboardText(void) {
    return clipboard ? strdup(clipboard) : NULL;
}

static bool hasClipboardText(void) {
    return clipboard && *clipboard;
}

static int showMessageBox(const char *title, const char *message, const char *const *buttons, int buttonCount) {
    LOG("message box: %s: %s", title, message);
    return 0;
}

// OpenGL comes from Mesa, or from MobileGlues if MOBILEGLUES contains its path, see tests/mobileglues/gles.py
static void *egl, *mobileglues;

#define EGL(name) ((__typeof__(&name))dlsym(egl, #name))

static EGLDisplay display;
static EGLConfig config;
static EGLSurface surface;

static bool glLoad(void) {
    if (display) return true;
    const char *path = getenv("MOBILEGLUES");
    // Before there is a context, because MobileGlues makes one of its own and shuts EGL down afterwards
    if (path && !(mobileglues = dlopen(path, RTLD_NOW | RTLD_GLOBAL))) LOG("%s", dlerror());
    egl = dlopen(path ? getenv("EGL_LIBRARY") : "libEGL.so.1", RTLD_NOW);
    display = path ? EGL(eglGetDisplay)(EGL_DEFAULT_DISPLAY)
                   : EGL(eglGetPlatformDisplay)(EGL_PLATFORM_SURFACELESS_MESA, EGL_DEFAULT_DISPLAY, NULL);
    const EGLint attributes[] = {
        EGL_SURFACE_TYPE, EGL_PBUFFER_BIT, EGL_RENDERABLE_TYPE, path ? EGL_OPENGL_ES3_BIT : EGL_OPENGL_BIT,
        EGL_RED_SIZE, 8, EGL_GREEN_SIZE, 8, EGL_BLUE_SIZE, 8, EGL_ALPHA_SIZE, 8, EGL_DEPTH_SIZE, 24, EGL_NONE
    };
    EGLint count = 0;
    bool ready = EGL(eglInitialize)(display, NULL, NULL) && EGL(eglBindAPI)(path ? EGL_OPENGL_ES_API : EGL_OPENGL_API) &&
        EGL(eglChooseConfig)(display, attributes, &config, 1, &count) && count > 0;
    const EGLint size[] = {EGL_WIDTH, 2048, EGL_HEIGHT, 2048, EGL_NONE};
    if (ready) surface = EGL(eglCreatePbufferSurface)(display, config, size);
    LOG("OpenGL %s", surface ? "ready" : "not available");
    return surface;
}

static void *glGetProcAddress(const char *name) {
    return mobileglues ? dlsym(mobileglues, name) : (void *)EGL(eglGetProcAddress)(name);
}

static bool glMakeCurrent(void *context) {
    return EGL(eglMakeCurrent)(display, context ? surface : EGL_NO_SURFACE, context ? surface : EGL_NO_SURFACE, context);
}

static void *glCreateContext(void *share) {
    const EGLint attributes[] = {
        EGL_CONTEXT_MAJOR_VERSION, 3, EGL_CONTEXT_MINOR_VERSION, 3,
        EGL_CONTEXT_OPENGL_PROFILE_MASK, EGL_CONTEXT_OPENGL_CORE_PROFILE_BIT, EGL_NONE
    };
    const EGLint es[] = {EGL_CONTEXT_MAJOR_VERSION, 3, EGL_NONE};
    EGLContext context = EGL(eglCreateContext)(display, config, share, mobileglues ? es : attributes);
    if (context) glMakeCurrent(context);
    return context;
}

static void glDestroyContext(void *context) {
    EGL(eglDestroyContext)(display, context);
}

static void glSetSwapInterval(int interval) {
    LOG("swap interval %d", interval);
}

static void glSwapBuffers(void) {
    EGL(eglSwapBuffers)(display, surface);
}

static const char *vulkanLibraryPath(void) {
    return "libvulkan.so.1";
}

static const char *vulkanSurfaceExtension(void) {
    return allowVulkan ? VK_EXT_HEADLESS_SURFACE_EXTENSION_NAME : NULL;
}

static int createVulkanSurface(void *instance, void *vkGetInstanceProcAddr, const void *allocator, uint64_t *surface) {
    PFN_vkCreateHeadlessSurfaceEXT create = (PFN_vkCreateHeadlessSurfaceEXT)
        ((PFN_vkGetInstanceProcAddr)vkGetInstanceProcAddr)(instance, "vkCreateHeadlessSurfaceEXT");
    const VkHeadlessSurfaceCreateInfoEXT info = {.sType = VK_STRUCTURE_TYPE_HEADLESS_SURFACE_CREATE_INFO_EXT};
    LOG("Vulkan surface");
    return create ? create(instance, &info, allocator, (VkSurfaceKHR *)surface) : VK_ERROR_EXTENSION_NOT_PRESENT;
}

static const AmethystSDLHost host = {
    AMETHYST_SDL_VERSION, getSurfaceSize, getRefreshRate, setRelativeMouse, openURL, setClipboardText,
    getClipboardText, hasClipboardText, showMessageBox, glLoad, glGetProcAddress, glCreateContext,
    glMakeCurrent, glDestroyContext, glSetSwapInterval, glSwapBuffers, vulkanLibraryPath,
    vulkanSurfaceExtension, createVulkanSurface
};

static void *readCommands(void *path) {
    char line[256];
    FILE *pipe = fopen(path, "r");
    while (pipe && fgets(line, sizeof(line), pipe)) {
        AmethystSDLEvent event = {0};
        int down = 0;
        line[strcspn(line, "\n")] = 0;
        if (sscanf(line, "key %d %d", &event.code, &down) == 2) {
            event.type = AMETHYST_SDL_KEY;
        } else if (sscanf(line, "button %d %d", &event.code, &down) == 2) {
            event.type = AMETHYST_SDL_BUTTON;
        } else if (sscanf(line, "motion %f %f", &event.x, &event.y) == 2) {
            event.type = AMETHYST_SDL_MOTION;
        } else if (sscanf(line, "relative %f %f", &event.x, &event.y) == 2) {
            event.type = AMETHYST_SDL_RELATIVE_MOTION;
        } else if (sscanf(line, "scroll %f %f", &event.x, &event.y) == 2) {
            event.type = AMETHYST_SDL_SCROLL;
        } else if (sscanf(line, "resize %d %d", &surfaceWidth, &surfaceHeight) == 2) {
            event.type = AMETHYST_SDL_SURFACE_CHANGED;
        } else if (!strcmp(line, "leave")) {
            prepareToLeave();
            continue;
        } else if (sscanf(line, "active %d", &down) == 1) {
            LOG("active %d %s", down, setActive(down, 1500) ? "done" : "failed");
            continue;
        } else if (!strncmp(line, "text ", 5)) {
            event.type = AMETHYST_SDL_TEXT;
            strncpy(event.text, line + 5, sizeof(event.text) - 1);
        } else {
            LOG("unknown command: %s", line);
            continue;
        }
        event.down = down;
        pushEvent(&event);
    }
    return NULL;
}

// Options: path of libSDL3.so, path of the pipe, vulkan or opengl, separated by commas
__attribute__((visibility("default"))) int Agent_OnLoad(void *vm, char *options, void *reserved) {
    static char copy[4096];
    strncpy(copy, options, sizeof(copy) - 1);
    char *library = strtok(copy, ","), *pipe = strtok(NULL, ","), *graphics = strtok(NULL, ",");
    allowVulkan = !strcmp(graphics, "vulkan");

    void *sdl = dlopen(library, RTLD_NOW);
    AmethystSDL_SetHost_t setHost = sdl ? (AmethystSDL_SetHost_t)dlsym(sdl, AMETHYST_SDL_SET_HOST) : NULL;
    if (!setHost || !setHost(&host)) {
        LOG("cannot connect to %s: %s", library, dlerror());
        return 1;
    }
    pushEvent = (AmethystSDL_PushEvent_t)dlsym(sdl, AMETHYST_SDL_PUSH_EVENT);
    prepareToLeave = (AmethystSDL_PrepareToLeave_t)dlsym(sdl, AMETHYST_SDL_PREPARE_TO_LEAVE);
    setActive = (AmethystSDL_SetActive_t)dlsym(sdl, AMETHYST_SDL_SET_ACTIVE);

    pthread_t thread;
    pthread_create(&thread, NULL, readCommands, pipe);
    LOG("connected to %s", library);
    return 0;
}
