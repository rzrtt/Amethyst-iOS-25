#import <QuartzCore/CAMetalLayer.h>

#import "SurfaceViewController.h"
#import "UIKit+hook.h"
#import "ios_uikit_bridge.h"
#import "sdl_bridge.h"

#include <dlfcn.h>
#include <unistd.h>

#include "glfw_keycodes.h"
#include "sdl3/amethyst_sdl.h"
#include "utils.h"

BOOL isUsingSDL;

static AmethystSDL_PushEvent_t pushEvent;
static AmethystSDL_PrepareToLeave_t prepareToLeave;
static AmethystSDL_SetActive_t setActive;
static BOOL vulkanAllowed;
static NSString *optionsPath;

// egl_bridge.m
int pojavInit(BOOL useStackQueue);
int pojavInitOpenGL();
void *pojavCreateContext(void *share);
void pojavMakeCurrent(void *context);
void pojavSwapBuffers();
void pojavSwapInterval(int interval);
// input_bridge_v3.m
void CallbackBridge_setGrabbing(BOOL grabbing);
void openURLGlobal(NSString *path);

BOOL SDLBridge_isNeededBy(NSDictionary *metadata) {
    for (NSDictionary *library in metadata[@"libraries"]) {
        if ([library[@"name"] hasPrefix:@"org.lwjgl:lwjgl-sdl:"]) return YES;
    }
    return NO;
}

#pragma mark Screen

static void getSurfaceSize(int *width, int *height) {
    *width = windowWidth;
    *height = windowHeight;
}

static float getRefreshRate(void) {
    return UIScreen.mainScreen.maximumFramesPerSecond;
}

// callback_SurfaceViewController_touchHotbar() has to know how large the hotbar is
static void updateGuiScale(void) {
    int scale = MAX(MIN(windowWidth / 320, windowHeight / 240), 1);
    NSString *options = [NSString stringWithContentsOfFile:optionsPath encoding:NSUTF8StringEncoding error:nil];
    for (NSString *line in [options componentsSeparatedByString:@"\n"]) {
        if (![line hasPrefix:@"guiScale:"]) continue;
        int selected = [line substringFromIndex:@"guiScale:".length].intValue;
        if (selected > 0) scale = MIN(scale, selected);
    }
    extern int guiScale;
    guiScale = scale;
}

static void setRelativeMouse(bool relative) {
    if (relative) updateGuiScale();
    CallbackBridge_setGrabbing(relative);
}

#pragma mark System

static bool openURL(const char *url) {
    openURLGlobal(@(url));
    return true;
}

static void setClipboardText(const char *text) {
    UIPasteboard.generalPasteboard.string = @(text) ?: @"";
}

static char *getClipboardText(void) {
    NSString *text = UIPasteboard.generalPasteboard.string;
    return text ? strdup(text.UTF8String) : NULL;
}

static bool hasClipboardText(void) {
    return UIPasteboard.generalPasteboard.hasStrings;
}

static int showMessageBox(const char *title, const char *message, const char *const *buttons, int buttonCount) {
    NSString *titleString = @(title) ?: @"", *messageString = @(message) ?: @"";
    NSLog(@"[SDL] %@: %@", titleString, messageString);
    if (NSThread.isMainThread) return -1;

    NSMutableArray<NSString *> *buttonTitles = [NSMutableArray new];
    for (int i = 0; i < buttonCount; i++) {
        [buttonTitles addObject:@(buttons[i]) ?: @""];
    }

    __block int result = -1;
    dispatch_semaphore_t answered = dispatch_semaphore_create(0);
    dispatch_async(dispatch_get_main_queue(), ^{
        // In a window of its own. The main one refuses a second alert, and then the game would wait for ever.
        UIWindow *window = [[UIWindow alloc] initWithWindowScene:UIWindow.mainWindow.windowScene];
        window.rootViewController = [UIViewController new];
        window.windowLevel = UIWindowLevelAlert + 1;
        [window makeKeyAndVisible];

        UIAlertController *alert = [UIAlertController alertControllerWithTitle:titleString
            message:messageString preferredStyle:UIAlertControllerStyleAlert];
        [buttonTitles enumerateObjectsUsingBlock:^(NSString *buttonTitle, NSUInteger i, BOOL *stop) {
            [alert addAction:[UIAlertAction actionWithTitle:buttonTitle style:UIAlertActionStyleDefault
            handler:^(UIAlertAction *action) {
                window.hidden = YES;
                [UIWindow.mainWindow makeKeyWindow];
                result = (int)i;
                dispatch_semaphore_signal(answered);
            }]];
        }];
        [window.rootViewController presentViewController:alert animated:YES completion:nil];
    });
    dispatch_semaphore_wait(answered, DISPATCH_TIME_FOREVER);
    return result;
}

#pragma mark OpenGL

static bool glLoad(void) {
    static BOOL loaded;
    if (!loaded) {
        pojavInit(NO);
        loaded = pojavInitOpenGL() == 0;
    }
    return loaded;
}

static void *glGetProcAddress(const char *name) {
    static void *renderer;
    if (!renderer) {
        renderer = dlopen([NSString stringWithFormat:@"@rpath/%s", getenv("AMETHYST_RENDERER")].UTF8String, RTLD_LAZY);
    }
    return dlsym(renderer, name);
}

static void *glCreateContext(void *share) {
    return pojavCreateContext(share);
}

static bool glMakeCurrent(void *context) {
    // OSMesa cannot let go of a context, and the game has only one anyway
    if (context || strncmp(getenv("AMETHYST_RENDERER"), "libOSMesa", 9)) {
        pojavMakeCurrent(context);
    }
    return true;
}

static void glDestroyContext(void *context) {
    // Only happens right before the app exits
}

static void glSetSwapInterval(int interval) {
    pojavSwapInterval(interval);
}

static void glSwapBuffers(void) {
    pojavSwapBuffers();
}

#pragma mark Vulkan

static const char *vulkanLibraryPath(void) {
    return [NSBundle.mainBundle.privateFrameworksPath stringByAppendingPathComponent:@"lwjgl34/libMoltenVK.dylib"].UTF8String;
}

static const char *vulkanSurfaceExtension(void) {
    // Zink draws into a plain CALayer, see GameSurfaceView
    BOOL supported = vulkanAllowed && [SurfaceViewController.surface.layer isKindOfClass:CAMetalLayer.class];
    return supported ? "VK_EXT_metal_surface" : NULL;
}

static int createVulkanSurface(void *instance, void *vkGetInstanceProcAddr, const void *allocator, uint64_t *surface) {
    // From vulkan_metal.h
    struct {
        int sType;
        const void *pNext;
        uint32_t flags;
        const void *pLayer;
    } createInfo = {
        1000217000, // VK_STRUCTURE_TYPE_METAL_SURFACE_CREATE_INFO_EXT
        NULL, 0, (__bridge const void *)SurfaceViewController.surface.layer
    };
    void *(*getInstanceProcAddr)(void *instance, const char *name) = vkGetInstanceProcAddr;
    int (*createMetalSurface)(void *instance, const void *createInfo, const void *allocator, uint64_t *surface) =
        getInstanceProcAddr(instance, "vkCreateMetalSurfaceEXT");
    return createMetalSurface ? createMetalSurface(instance, &createInfo, allocator, surface)
        : -7; // VK_ERROR_EXTENSION_NOT_PRESENT
}

#pragma mark Connection

static const AmethystSDLHost host = {
    .version = AMETHYST_SDL_VERSION,
    .getSurfaceSize = getSurfaceSize,
    .getRefreshRate = getRefreshRate,
    .setRelativeMouse = setRelativeMouse,
    .openURL = openURL,
    .setClipboardText = setClipboardText,
    .getClipboardText = getClipboardText,
    .hasClipboardText = hasClipboardText,
    .showMessageBox = showMessageBox,
    .glLoad = glLoad,
    .glGetProcAddress = glGetProcAddress,
    .glCreateContext = glCreateContext,
    .glMakeCurrent = glMakeCurrent,
    .glDestroyContext = glDestroyContext,
    .glSetSwapInterval = glSetSwapInterval,
    .glSwapBuffers = glSwapBuffers,
    .vulkanLibraryPath = vulkanLibraryPath,
    .vulkanSurfaceExtension = vulkanSurfaceExtension,
    .createVulkanSurface = createVulkanSurface
};

NSString *SDLBridge_connect(BOOL allowVulkan, NSString *gameDir) {
    vulkanAllowed = allowVulkan;
    optionsPath = [gameDir stringByAppendingPathComponent:@"options.txt"];

    // The same file that LWJGL loads later
    NSString *path = [NSBundle.mainBundle.privateFrameworksPath stringByAppendingPathComponent:@"lwjgl34/libSDL3.dylib"];
    void *sdl = dlopen(path.UTF8String, RTLD_NOW);
    if (!sdl) return @(dlerror());

    AmethystSDL_SetHost_t setHost = dlsym(sdl, AMETHYST_SDL_SET_HOST);
    if (!setHost || !setHost(&host)) {
        return [NSString stringWithFormat:@"%@ does not belong to this launcher", path];
    }
    pushEvent = dlsym(sdl, AMETHYST_SDL_PUSH_EVENT);
    prepareToLeave = dlsym(sdl, AMETHYST_SDL_PREPARE_TO_LEAVE);
    setActive = dlsym(sdl, AMETHYST_SDL_SET_ACTIVE);
    return nil;
}

static void push(AmethystSDLEvent event) {
    if (pushEvent) pushEvent(&event);
}

#pragma mark Input

// Numbers of SDL_scancode.h. Those are also the ones of the USB HID usage tables.
enum {
    SCANCODE_LCTRL = 224,
    SCANCODE_RCTRL = 228,
    SCANCODE_LGUI = 227,
    SCANCODE_RGUI = 231
};

static int scancodeForKey(int glfwKey) {
    if (glfwKey >= GLFW_KEY_A && glfwKey <= GLFW_KEY_Z) return glfwKey - GLFW_KEY_A + 4;
    if (glfwKey >= GLFW_KEY_1 && glfwKey <= GLFW_KEY_9) return glfwKey - GLFW_KEY_1 + 30;
    if (glfwKey >= GLFW_KEY_F1 && glfwKey <= GLFW_KEY_F12) return glfwKey - GLFW_KEY_F1 + 58;
    if (glfwKey >= GLFW_KEY_F13 && glfwKey <= GLFW_KEY_F24) return glfwKey - GLFW_KEY_F13 + 104;
    if (glfwKey >= GLFW_KEY_NUMPAD_1 && glfwKey <= GLFW_KEY_NUMPAD_9) return glfwKey - GLFW_KEY_NUMPAD_1 + 89;
    switch (glfwKey) {
        case GLFW_KEY_0:                return 39;
        case GLFW_KEY_ENTER:            return 40;
        case GLFW_KEY_ESCAPE:           return 41;
        case GLFW_KEY_BACKSPACE:        return 42;
        case GLFW_KEY_TAB:              return 43;
        case GLFW_KEY_SPACE:            return 44;
        case GLFW_KEY_MINUS:            return 45;
        case GLFW_KEY_EQUAL:            return 46;
        case GLFW_KEY_LEFT_BRACKET:     return 47;
        case GLFW_KEY_RIGHT_BRACKET:    return 48;
        case GLFW_KEY_BACKSLASH:        return 49;
        case GLFW_KEY_WORLD_1:          return 50;
        case GLFW_KEY_SEMICOLON:        return 51;
        case GLFW_KEY_APOSTROPHE:       return 52;
        case GLFW_KEY_GRAVE_ACCENT:     return 53;
        case GLFW_KEY_COMMA:            return 54;
        case GLFW_KEY_PERIOD:           return 55;
        case GLFW_KEY_SLASH:            return 56;
        case GLFW_KEY_CAPS_LOCK:        return 57;
        case GLFW_KEY_PRINT_SCREEN:     return 70;
        case GLFW_KEY_SCROLL_LOCK:      return 71;
        case GLFW_KEY_PAUSE:            return 72;
        case GLFW_KEY_INSERT:           return 73;
        case GLFW_KEY_HOME:             return 74;
        case GLFW_KEY_PAGE_UP:          return 75;
        case GLFW_KEY_DELETE:           return 76;
        case GLFW_KEY_END:              return 77;
        case GLFW_KEY_PAGE_DOWN:        return 78;
        case GLFW_KEY_DPAD_RIGHT:       return 79;
        case GLFW_KEY_DPAD_LEFT:        return 80;
        case GLFW_KEY_DPAD_DOWN:        return 81;
        case GLFW_KEY_DPAD_UP:          return 82;
        case GLFW_KEY_NUM_LOCK:         return 83;
        case GLFW_KEY_NUMPAD_DIVIDE:    return 84;
        case GLFW_KEY_NUMPAD_MULTIPLY:  return 85;
        case GLFW_KEY_NUMPAD_SUBTRACT:  return 86;
        case GLFW_KEY_NUMPAD_ADD:       return 87;
        case GLFW_KEY_NUMPAD_ENTER:     return 88;
        case GLFW_KEY_NUMPAD_0:         return 98;
        case GLFW_KEY_NUMPAD_DECIMAL:   return 99;
        case GLFW_KEY_WORLD_2:          return 100;
        case GLFW_KEY_NUMPAD_EQUAL:     return 103;
        case GLFW_KEY_MENU:             return 101;
        case GLFW_KEY_LEFT_CONTROL:     return SCANCODE_LCTRL;
        case GLFW_KEY_LEFT_SHIFT:       return 225;
        case GLFW_KEY_LEFT_ALT:         return 226;
        case GLFW_KEY_LEFT_SUPER:       return SCANCODE_LGUI;
        case GLFW_KEY_RIGHT_CONTROL:    return SCANCODE_RCTRL;
        case GLFW_KEY_RIGHT_SHIFT:      return 229;
        case GLFW_KEY_RIGHT_ALT:        return 230;
        case GLFW_KEY_RIGHT_SUPER:      return SCANCODE_RGUI;
        default:                        return 0;
    }
}

static void sendScancode(int scancode, BOOL down) {
    if (scancode == 0) return;
    push((AmethystSDLEvent){.type = AMETHYST_SDL_KEY, .code = scancode, .down = down});
    // The game takes this for a Mac and expects the Command key where the player presses Control
    if (scancode == SCANCODE_LCTRL) {
        push((AmethystSDLEvent){.type = AMETHYST_SDL_KEY, .code = SCANCODE_LGUI, .down = down});
    } else if (scancode == SCANCODE_RCTRL) {
        push((AmethystSDLEvent){.type = AMETHYST_SDL_KEY, .code = SCANCODE_RGUI, .down = down});
    }
}

void SDLBridge_sendKey(int glfwKey, BOOL down) {
    sendScancode(scancodeForKey(glfwKey), down);
}

void SDLBridge_sendHardwareKey(UIKeyboardHIDUsage key, BOOL down) {
    sendScancode((int)key, down);
}

void SDLBridge_sendChar(unichar character) {
    // Characters outside of the basic plane, such as emoji, arrive in two halves
    static unichar highSurrogate;
    if (CFStringIsSurrogateHighCharacter(character)) {
        highSurrogate = character;
        return;
    }
    unichar characters[] = {highSurrogate, character};
    BOOL isPair = highSurrogate && CFStringIsSurrogateLowCharacter(character);
    highSurrogate = 0;

    NSString *text = isPair ? [NSString stringWithCharacters:characters length:2]
        : [NSString stringWithCharacters:&character length:1];
    AmethystSDLEvent event = {.type = AMETHYST_SDL_TEXT};
    if ([text getCString:event.text maxLength:sizeof(event.text) encoding:NSUTF8StringEncoding]) {
        push(event);
    }
}

void SDLBridge_sendCursor(char event, CGFloat x, CGFloat y) {
    if (event == ACTION_MOVE_MOTION) {
        push((AmethystSDLEvent){.type = AMETHYST_SDL_RELATIVE_MOTION, .x = x, .y = y});
    } else if (!isGrabbing) {
        push((AmethystSDLEvent){.type = AMETHYST_SDL_MOTION, .x = x, .y = y});
    }
}

void SDLBridge_sendMouseButton(int glfwButton, BOOL down) {
    if (glfwButton < 0) return;
    // SDL counts from 1 and has the middle button second
    int button = glfwButton == GLFW_MOUSE_BUTTON_RIGHT ? 3 : glfwButton == GLFW_MOUSE_BUTTON_MIDDLE ? 2 : glfwButton + 1;
    push((AmethystSDLEvent){.type = AMETHYST_SDL_BUTTON, .code = button, .down = down});
}

void SDLBridge_sendScroll(CGFloat x, CGFloat y) {
    push((AmethystSDLEvent){.type = AMETHYST_SDL_SCROLL, .x = x, .y = y});
}

void SDLBridge_surfaceChanged(void) {
    push((AmethystSDLEvent){.type = AMETHYST_SDL_SURFACE_CHANGED});
}

void SDLBridge_prepareToLeave(void) {
    if (prepareToLeave) prepareToLeave();
}

void SDLBridge_setActive(BOOL active) {
    if (!setActive) return;
    // Not for ever. The game may be busy loading, or wait for the main thread itself.
    BOOL done = setActive(active, 1500);
    if (active) return;
    if (done) {
        // The GPU has to have started with the last frame, iOS stops everything else
        usleep(50000);
    }
    NSLog(@"[SDL] The game %@ in the background", done ? @"pauses" : @"does not pause");
}
