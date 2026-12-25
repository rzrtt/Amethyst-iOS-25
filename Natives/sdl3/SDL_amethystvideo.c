/*
 * SDL 3 video driver for running Minecraft 26.3 and later inside the launcher.
 *
 * The UIKit driver of SDL expects to own the app: it opens windows, runs the event loop and has to be
 * called on the main thread. Here the launcher owns the app and the game is a guest on a thread of its
 * own. So this driver knows a single screen, the game surface of the launcher, and everything else
 * comes from the launcher through amethyst_sdl.h.
 *
 * This file is not part of SDL. scripts/build_sdl3.sh compiles it into SDL, see Natives/sdl3/README.md.
 */
#include "SDL_internal.h"

#ifdef SDL_VIDEO_DRIVER_PRIVATE

#include <stdlib.h>

#define SDL_MAIN_NOIMPL
#include <SDL3/SDL_main.h>

// Has to come before SDL_sysvideo.h, both define the Vulkan handles
#include "../SDL_vulkan_internal.h"
#include "../SDL_sysvideo.h"
#include "../../events/SDL_events_c.h"
#include "amethyst_sdl.h"

// SDL_DECLSPEC is empty inside of SDL where it has its dynamic API
#define EXPORT __attribute__((visibility("default")))

#define EVENT_CAPACITY 4096

// The game goes at least this often through its main loop before it stands still. It needs that to react to the
// Escape key, with which the launcher opens the menu and thereby stops the world. This starts while the app is still
// on the screen: a picture that nobody shows any more can keep the GPU waiting until it gives up.
#define ROUNDS_BEFORE_PAUSE 4

static AmethystSDLHost host;

// Input arrives on the main thread of the app, while SDL wants it on the thread that pumps events
static struct
{
    SDL_Mutex *lock;
    AmethystSDLEvent events[EVENT_CAPACITY];
    int first, count;

    SDL_Condition *activeChanged;
    bool leaving, inBackground, paused;
} queue;

// Interface for the launcher

EXPORT bool AmethystSDL_SetHost(const AmethystSDLHost *newHost)
{
    if (newHost->version != AMETHYST_SDL_VERSION || queue.lock) {
        return false;
    }
    host = *newHost;
    queue.activeChanged = SDL_CreateCondition();
    queue.lock = SDL_CreateMutex();
    // SDL insists on this where main() belongs to the app
    SDL_SetMainReady();
    return queue.lock && queue.activeChanged;
}

EXPORT void AmethystSDL_PushEvent(const AmethystSDLEvent *event)
{
    if (!queue.lock) {
        return;
    }
    SDL_LockMutex(queue.lock);
    AmethystSDLEvent *last = queue.count > 0 ? &queue.events[(queue.first + queue.count - 1) % EVENT_CAPACITY] : NULL;
    if (last && last->type == event->type && event->type == AMETHYST_SDL_MOTION) {
        *last = *event;
    } else if (last && last->type == event->type && event->type == AMETHYST_SDL_RELATIVE_MOTION) {
        last->x += event->x;
        last->y += event->y;
    } else if (queue.count < EVENT_CAPACITY) {
        queue.events[(queue.first + queue.count++) % EVENT_CAPACITY] = *event;
    }
    SDL_UnlockMutex(queue.lock);
}

EXPORT void AmethystSDL_PrepareToLeave(void)
{
    if (!queue.lock) {
        return;
    }
    SDL_LockMutex(queue.lock);
    queue.leaving = true;
    SDL_UnlockMutex(queue.lock);
}

EXPORT bool AmethystSDL_SetActive(bool active, int timeout)
{
    const Uint64 end = SDL_GetTicks() + timeout;
    bool done;

    if (!queue.lock) {
        return true;
    }
    SDL_LockMutex(queue.lock);
    queue.leaving = queue.inBackground = !active;
    SDL_BroadcastCondition(queue.activeChanged);
    while (!active && !queue.paused) {
        const Uint64 now = SDL_GetTicks();
        if (now >= end) {
            break;
        }
        SDL_WaitConditionTimeout(queue.activeChanged, queue.lock, (Sint32)(end - now));
    }
    done = active || queue.paused;
    SDL_UnlockMutex(queue.lock);
    return done;
}

/* iOS does not let an app use the GPU in the background. OpenGL would only draw nothing, but Vulkan loses its
 * device for good and the game ends. It would not even stop drawing if its window was minimized, so keep it
 * here, where it comes by once per frame. Returns whether that has happened. */
static bool PauseInBackground(void)
{
    static int rounds;
    bool hasPaused = false;

    SDL_LockMutex(queue.lock);
    if (!queue.leaving) {
        rounds = 0;
    } else if (++rounds >= ROUNDS_BEFORE_PAUSE && queue.inBackground) {
        queue.paused = true;
        SDL_BroadcastCondition(queue.activeChanged);
        while (queue.inBackground) {
            SDL_WaitCondition(queue.activeChanged, queue.lock);
        }
        queue.paused = false;
        rounds = 0;
        hasPaused = true;
    }
    SDL_UnlockMutex(queue.lock);
    return hasPaused;
}

static bool NextEvent(AmethystSDLEvent *event)
{
    bool available;
    SDL_LockMutex(queue.lock);
    available = queue.count > 0;
    if (available) {
        *event = queue.events[queue.first];
        queue.first = (queue.first + 1) % EVENT_CAPACITY;
        --queue.count;
    }
    SDL_UnlockMutex(queue.lock);
    return available;
}

// Display and windows

static void GetDesktopMode(SDL_DisplayMode *mode)
{
    SDL_zerop(mode);
    mode->format = SDL_PIXELFORMAT_XRGB8888;
    mode->refresh_rate = host.getRefreshRate();
    host.getSurfaceSize(&mode->w, &mode->h);
}

/* Every window covers the whole surface, whatever the game asks for. It takes a requested size and
 * position for granted until an event says otherwise, and SDL does not send one if nothing has changed.
 * So first agree and then correct it. */
static void ResetWindowSize(SDL_Window *window)
{
    int w, h;
    host.getSurfaceSize(&w, &h);
    SDL_SendWindowEvent(window, SDL_EVENT_WINDOW_RESIZED, window->pending.w, window->pending.h);
    SDL_SendWindowEvent(window, SDL_EVENT_WINDOW_RESIZED, w, h);
}

static void AMETHYST_SetWindowSize(SDL_VideoDevice *_this, SDL_Window *window)
{
    ResetWindowSize(window);
}

static bool AMETHYST_SetWindowPosition(SDL_VideoDevice *_this, SDL_Window *window)
{
    SDL_SendWindowEvent(window, SDL_EVENT_WINDOW_MOVED, window->pending.x, window->pending.y);
    SDL_SendWindowEvent(window, SDL_EVENT_WINDOW_MOVED, 0, 0);
    return true;
}

static bool AMETHYST_CreateWindow(SDL_VideoDevice *_this, SDL_Window *window, SDL_PropertiesID create_props)
{
    SDL_Rect bounds = { 0, 0, 0, 0 };
    host.getSurfaceSize(&bounds.w, &bounds.h);
    window->windowed = window->floating = bounds;
    window->x = bounds.x;
    window->y = bounds.y;
    window->w = bounds.w;
    window->h = bounds.h;
    return true;
}

static void AMETHYST_GetWindowSizeInPixels(SDL_VideoDevice *_this, SDL_Window *window, int *w, int *h)
{
    host.getSurfaceSize(w, h);
}

static SDL_FullscreenResult AMETHYST_SetWindowFullscreen(SDL_VideoDevice *_this, SDL_Window *window, SDL_VideoDisplay *display, SDL_FullscreenOp fullscreen)
{
    return SDL_FULLSCREEN_SUCCEEDED;
}

static bool AMETHYST_SetWindowIcon(SDL_VideoDevice *_this, SDL_Window *window, SDL_Surface *icon)
{
    return true;
}

static void AMETHYST_RestoreWindow(SDL_VideoDevice *_this, SDL_Window *window)
{
}

// Without this, SDL takes a position that the game sets during fullscreen for the real one
static bool AMETHYST_SyncWindow(SDL_VideoDevice *_this, SDL_Window *window)
{
    return true;
}

static void SurfaceChanged(SDL_VideoDevice *_this)
{
    SDL_DisplayMode mode;
    SDL_Window *window;

    GetDesktopMode(&mode);
    SDL_SetDesktopDisplayMode(_this->displays[0], &mode);
    for (window = _this->windows; window; window = window->next) {
        SDL_SendWindowEvent(window, SDL_EVENT_WINDOW_RESIZED, mode.w, mode.h);
    }
}

// Input

// Nobody tells about keys and buttons that are let go of while the app is in the background
static void ReleaseEverything(void)
{
    int button;
    SDL_ResetKeyboard();
    for (button = 1; button <= 8; ++button) {
        SDL_SendMouseButton(0, SDL_GetKeyboardFocus(), SDL_DEFAULT_MOUSE_ID, (Uint8)button, false);
    }
}

/* A button on the screen or on a controller can stand for something else once a menu has opened or closed, and
 * then the launcher releases something else than it has pressed. SDL would ignore the next press of what is still
 * down, so release it first. It ignores that in turn for everything that is not down. */
static void HandleEvent(SDL_VideoDevice *_this, const AmethystSDLEvent *event)
{
    SDL_Window *window = SDL_GetKeyboardFocus();

    switch (event->type) {
    case AMETHYST_SDL_KEY:
        if (event->down) {
            SDL_SendKeyboardKey(0, SDL_DEFAULT_KEYBOARD_ID, 0, (SDL_Scancode)event->code, false);
        }
        SDL_SendKeyboardKey(0, SDL_DEFAULT_KEYBOARD_ID, 0, (SDL_Scancode)event->code, event->down);
        break;
    case AMETHYST_SDL_TEXT:
        SDL_SendKeyboardText(event->text);
        break;
    case AMETHYST_SDL_MOTION:
        if (window) {
            // The edge of the surface already counts as outside, and SDL drops clicks there
            float x = SDL_clamp(event->x, 0.0f, (float)(window->w - 1));
            float y = SDL_clamp(event->y, 0.0f, (float)(window->h - 1));
            SDL_SendMouseMotion(0, window, SDL_DEFAULT_MOUSE_ID, false, x, y);
        }
        break;
    case AMETHYST_SDL_RELATIVE_MOTION:
        SDL_SendMouseMotion(0, window, SDL_DEFAULT_MOUSE_ID, true, event->x, event->y);
        break;
    case AMETHYST_SDL_BUTTON:
        if (event->down) {
            SDL_SendMouseButton(0, window, SDL_DEFAULT_MOUSE_ID, (Uint8)event->code, false);
        }
        SDL_SendMouseButton(0, window, SDL_DEFAULT_MOUSE_ID, (Uint8)event->code, event->down);
        break;
    case AMETHYST_SDL_SCROLL:
        SDL_SendMouseWheel(0, window, SDL_DEFAULT_MOUSE_ID, event->x, event->y, SDL_MOUSEWHEEL_NORMAL);
        break;
    case AMETHYST_SDL_SURFACE_CHANGED:
        SurfaceChanged(_this);
        break;
    }
}

static void AMETHYST_PumpEvents(SDL_VideoDevice *_this)
{
    AmethystSDLEvent event;

    if (PauseInBackground()) {
        ReleaseEverything();
    }
    while (NextEvent(&event)) {
        HandleEvent(_this, &event);
    }
}

static bool AMETHYST_SetRelativeMouseMode(bool enabled)
{
    host.setRelativeMouse(enabled);
    return true;
}

// The pointer looks the same everywhere, but the game complains if it cannot create the others
static SDL_Cursor *AMETHYST_CreateSystemCursor(SDL_SystemCursor id)
{
    return (SDL_Cursor *)SDL_calloc(1, sizeof(SDL_Cursor));
}

// Clipboard and dialogs

static bool AMETHYST_SetClipboardText(SDL_VideoDevice *_this, const char *text)
{
    host.setClipboardText(text);
    return true;
}

static char *AMETHYST_GetClipboardText(SDL_VideoDevice *_this)
{
    char *text = host.getClipboardText();
    char *copy = SDL_strdup(text ? text : "");
    free(text);
    return copy;
}

static bool AMETHYST_HasClipboardText(SDL_VideoDevice *_this)
{
    return host.hasClipboardText();
}

static bool ShowMessageBox(const SDL_MessageBoxData *data, int *buttonID)
{
    const char *buttons[8];
    int i, count = SDL_min(data->numbuttons, (int)SDL_arraysize(buttons));

    if (!host.showMessageBox) {
        return SDL_Unsupported();
    }
    for (i = 0; i < count; ++i) {
        buttons[i] = data->buttons[i].text;
    }
    i = host.showMessageBox(data->title, data->message, buttons, count);
    *buttonID = i >= 0 && i < count ? data->buttons[i].buttonID : -1;
    return true;
}

static bool AMETHYST_ShowMessageBox(SDL_VideoDevice *_this, const SDL_MessageBoxData *data, int *buttonID)
{
    return ShowMessageBox(data, buttonID);
}

// OpenGL

static bool AMETHYST_GL_LoadLibrary(SDL_VideoDevice *_this, const char *path)
{
    return host.glLoad() || SDL_SetError("The launcher could not load its OpenGL renderer");
}

static void AMETHYST_GL_UnloadLibrary(SDL_VideoDevice *_this)
{
}

static SDL_FunctionPointer AMETHYST_GL_GetProcAddress(SDL_VideoDevice *_this, const char *proc)
{
    return (SDL_FunctionPointer)host.glGetProcAddress(proc);
}

static SDL_GLContext AMETHYST_GL_CreateContext(SDL_VideoDevice *_this, SDL_Window *window)
{
    void *share = _this->gl_config.share_with_current_context ? SDL_GL_GetCurrentContext() : NULL;
    SDL_GLContext context = (SDL_GLContext)host.glCreateContext(share);
    if (!context) {
        SDL_SetError("The launcher could not create an OpenGL context");
    }
    return context;
}

static bool AMETHYST_GL_MakeCurrent(SDL_VideoDevice *_this, SDL_Window *window, SDL_GLContext context)
{
    return host.glMakeCurrent(context) || SDL_SetError("The launcher could not make the OpenGL context current");
}

static bool AMETHYST_GL_SetSwapInterval(SDL_VideoDevice *_this, int interval)
{
    host.glSetSwapInterval(interval);
    return true;
}

static bool AMETHYST_GL_SwapWindow(SDL_VideoDevice *_this, SDL_Window *window)
{
    host.glSwapBuffers();
    return true;
}

static bool AMETHYST_GL_DestroyContext(SDL_VideoDevice *_this, SDL_GLContext context)
{
    host.glDestroyContext(context);
    return true;
}

// Vulkan

static void AMETHYST_Vulkan_UnloadLibrary(SDL_VideoDevice *_this)
{
    if (_this->vulkan_config.loader_handle) {
        SDL_UnloadObject(_this->vulkan_config.loader_handle);
        _this->vulkan_config.loader_handle = NULL;
    }
}

static bool AMETHYST_Vulkan_LoadLibrary(SDL_VideoDevice *_this, const char *path)
{
    PFN_vkGetInstanceProcAddr vkGetInstanceProcAddr;

    if (!host.vulkanSurfaceExtension()) {
        return SDL_SetError("The renderer that is selected in the launcher uses OpenGL");
    }
    if (!path) {
        path = host.vulkanLibraryPath();
    }
    _this->vulkan_config.loader_handle = SDL_LoadObject(path);
    if (!_this->vulkan_config.loader_handle) {
        return false;
    }
    SDL_strlcpy(_this->vulkan_config.loader_path, path, SDL_arraysize(_this->vulkan_config.loader_path));

    vkGetInstanceProcAddr = (PFN_vkGetInstanceProcAddr)SDL_LoadFunction(_this->vulkan_config.loader_handle, "vkGetInstanceProcAddr");
    if (!vkGetInstanceProcAddr) {
        AMETHYST_Vulkan_UnloadLibrary(_this);
        return false;
    }
    _this->vulkan_config.vkGetInstanceProcAddr = (SDL_FunctionPointer)vkGetInstanceProcAddr;
    _this->vulkan_config.vkEnumerateInstanceExtensionProperties =
        (SDL_FunctionPointer)vkGetInstanceProcAddr(VK_NULL_HANDLE, "vkEnumerateInstanceExtensionProperties");
    return true;
}

static char const *const *AMETHYST_Vulkan_GetInstanceExtensions(SDL_VideoDevice *_this, Uint32 *count)
{
    static const char *extensions[] = { VK_KHR_SURFACE_EXTENSION_NAME, NULL };
    extensions[1] = host.vulkanSurfaceExtension();
    *count = SDL_arraysize(extensions);
    return extensions;
}

static bool AMETHYST_Vulkan_CreateSurface(SDL_VideoDevice *_this, SDL_Window *window, VkInstance instance, const struct VkAllocationCallbacks *allocator, VkSurfaceKHR *surface)
{
    uint64_t handle = 0;
    int result = host.createVulkanSurface(instance, (void *)_this->vulkan_config.vkGetInstanceProcAddr, allocator, &handle);
    if (result != VK_SUCCESS) {
        return SDL_SetError("The launcher could not create a Vulkan surface: %s", SDL_Vulkan_GetResultString((VkResult)result));
    }
    *surface = (VkSurfaceKHR)handle;
    return true;
}

static void AMETHYST_Vulkan_DestroySurface(SDL_VideoDevice *_this, VkInstance instance, VkSurfaceKHR surface, const struct VkAllocationCallbacks *allocator)
{
    SDL_Vulkan_DestroySurface_Internal(_this->vulkan_config.vkGetInstanceProcAddr, instance, surface, allocator);
}

// The driver

static bool AMETHYST_VideoInit(SDL_VideoDevice *_this)
{
    SDL_Mouse *mouse = SDL_GetMouse();
    SDL_DisplayMode mode;

    GetDesktopMode(&mode);
    if (SDL_AddBasicVideoDisplay(&mode) == 0) {
        return false;
    }

    mouse->SetRelativeMouseMode = AMETHYST_SetRelativeMouseMode;
    mouse->CreateSystemCursor = AMETHYST_CreateSystemCursor;
    SDL_AddMouse(SDL_DEFAULT_MOUSE_ID, NULL);
    SDL_AddKeyboard(SDL_DEFAULT_KEYBOARD_ID, NULL);
    return true;
}

static void AMETHYST_VideoQuit(SDL_VideoDevice *_this)
{
}

static void AMETHYST_DeleteDevice(SDL_VideoDevice *device)
{
    SDL_free(device);
}

static SDL_VideoDevice *AMETHYST_CreateDevice(void)
{
    SDL_VideoDevice *device;

    if (!queue.lock) {
        SDL_SetError("The launcher did not connect to SDL");
        return NULL;
    }
    device = (SDL_VideoDevice *)SDL_calloc(1, sizeof(SDL_VideoDevice));
    if (!device) {
        return NULL;
    }

    device->VideoInit = AMETHYST_VideoInit;
    device->VideoQuit = AMETHYST_VideoQuit;
    device->PumpEvents = AMETHYST_PumpEvents;
    device->free = AMETHYST_DeleteDevice;

    device->CreateSDLWindow = AMETHYST_CreateWindow;
    device->SetWindowIcon = AMETHYST_SetWindowIcon;
    device->SetWindowPosition = AMETHYST_SetWindowPosition;
    device->SetWindowSize = AMETHYST_SetWindowSize;
    device->GetWindowSizeInPixels = AMETHYST_GetWindowSizeInPixels;
    device->SetWindowFullscreen = AMETHYST_SetWindowFullscreen;
    device->RestoreWindow = AMETHYST_RestoreWindow;
    device->SyncWindow = AMETHYST_SyncWindow;

    device->SetClipboardText = AMETHYST_SetClipboardText;
    device->GetClipboardText = AMETHYST_GetClipboardText;
    device->HasClipboardText = AMETHYST_HasClipboardText;
    device->ShowMessageBox = AMETHYST_ShowMessageBox;

    device->GL_LoadLibrary = AMETHYST_GL_LoadLibrary;
    device->GL_UnloadLibrary = AMETHYST_GL_UnloadLibrary;
    device->GL_GetProcAddress = AMETHYST_GL_GetProcAddress;
    device->GL_CreateContext = AMETHYST_GL_CreateContext;
    device->GL_MakeCurrent = AMETHYST_GL_MakeCurrent;
    device->GL_SetSwapInterval = AMETHYST_GL_SetSwapInterval;
    device->GL_SwapWindow = AMETHYST_GL_SwapWindow;
    device->GL_DestroyContext = AMETHYST_GL_DestroyContext;

    device->Vulkan_LoadLibrary = AMETHYST_Vulkan_LoadLibrary;
    device->Vulkan_UnloadLibrary = AMETHYST_Vulkan_UnloadLibrary;
    device->Vulkan_GetInstanceExtensions = AMETHYST_Vulkan_GetInstanceExtensions;
    device->Vulkan_CreateSurface = AMETHYST_Vulkan_CreateSurface;
    device->Vulkan_DestroySurface = AMETHYST_Vulkan_DestroySurface;

    return device;
}

VideoBootStrap PRIVATE_bootstrap = {
    "amethyst", "Game surface of the Amethyst launcher",
    AMETHYST_CreateDevice,
    ShowMessageBox,
    false
};

#ifdef SDL_PLATFORM_IOS

/* The rest is part of the UIKit driver, which is not built, and of a file that calls UIApplication on
 * the thread of the game. */

#include "../../misc/SDL_sysurl.h"

bool SDL_SYS_OpenURL(const char *url)
{
    return host.openURL(url) || SDL_SetError("iOS cannot open this address");
}

bool SDL_IsIPad(void)
{
    return false;
}

bool SDL_IsAppleTV(void)
{
    return false;
}

void SDL_UpdateLifecycleObserver(void)
{
}

int SDL_RunApp(int argc, char *argv[], SDL_main_func mainFunction, void *reserved)
{
    return mainFunction(argc, argv);
}

#endif // SDL_PLATFORM_IOS

#endif // SDL_VIDEO_DRIVER_PRIVATE
