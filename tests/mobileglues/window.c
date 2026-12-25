// GLFW for run.py. LWJGL loads this library instead of its libglfw.so, which still does everything that is not in
// here. There is no display: GLFW runs with its "null" platform and the game draws into a pbuffer. run.py sends the
// input through a pipe, one command per line.
//
// EGL_LIBRARY is what makes the context: OpenGL from Mesa, or OpenGL ES if MOBILEGLUES contains the path of a build.

#define _GNU_SOURCE
#include <dlfcn.h>
#include <pthread.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#include <EGL/egl.h>
#include <EGL/eglext.h>
#include <GLES3/gl3.h>

#define EXPORT __attribute__((visibility("default")))
#define LOG(...) (printf("[window] " __VA_ARGS__), putchar('\n'), fflush(stdout))

typedef struct Window Window;
typedef void (*KeyCallback)(Window *, int key, int scancode, int action, int modifiers);
typedef void (*CharCallback)(Window *, unsigned int codepoint);
typedef void (*ButtonCallback)(Window *, int button, int action, int modifiers);
typedef void (*PositionCallback)(Window *, double x, double y);

// From the real library
enum { GLFW_CLIENT_API = 0x22001, GLFW_NO_API = 0, GLFW_PLATFORM = 0x50003, GLFW_PLATFORM_NULL = 0x60005 };
void glfwInitHint(int hint, int value);
void glfwWindowHint(int hint, int value);
void glfwSetWindowShouldClose(Window *window, int value);

static void *load(const char *path, int mode) {
    void *library = path ? dlopen(path, mode) : NULL;
    if (!library) {
        LOG("cannot load %s: %s", path, path ? dlerror() : "no path");
        exit(1);
    }
    return library;
}

static void *realFunction(const char *name) {
    static void *library;
    if (!library) library = load(getenv("GLFW_LIBRARY"), RTLD_NOW);
    return dlsym(library, name);
}

static void *egl;

#define REAL(name) ((__typeof__(&name))realFunction(#name))
#define EGL(name) ((__typeof__(&name))dlsym(egl, #name))
#define GL(name) ((__typeof__(&name))EGL(eglGetProcAddress)(#name))

static Window *window;
static int windowWidth, windowHeight;
static EGLDisplay display;
static EGLSurface surface;
static EGLContext context;

static KeyCallback keyCallback;
static CharCallback charCallback;
static ButtonCallback buttonCallback;
static PositionCallback positionCallback;

EXPORT int glfwInit(void) {
    // Before there is a context, because MobileGlues makes one of its own and shuts EGL down afterwards. It looks for
    // its functions among the global ones.
    if (getenv("MOBILEGLUES")) load(getenv("MOBILEGLUES"), RTLD_NOW | RTLD_GLOBAL);
    glfwInitHint(GLFW_PLATFORM, GLFW_PLATFORM_NULL);
    return REAL(glfwInit)();
}

EXPORT Window *glfwCreateWindow(int width, int height, const char *title, void *monitor, Window *share) {
    glfwWindowHint(GLFW_CLIENT_API, GLFW_NO_API);
    window = REAL(glfwCreateWindow)(width, height, title, NULL, NULL);
    windowWidth = width;
    windowHeight = height;

    egl = load(getenv("EGL_LIBRARY"), RTLD_NOW);
    bool es = getenv("MOBILEGLUES");
    display = es ? EGL(eglGetDisplay)(EGL_DEFAULT_DISPLAY)
                 : EGL(eglGetPlatformDisplay)(EGL_PLATFORM_SURFACELESS_MESA, EGL_DEFAULT_DISPLAY, NULL);
    const EGLint attributes[] = {
        EGL_SURFACE_TYPE, EGL_PBUFFER_BIT, EGL_RENDERABLE_TYPE, es ? EGL_OPENGL_ES3_BIT : EGL_OPENGL_BIT,
        EGL_RED_SIZE, 8, EGL_GREEN_SIZE, 8, EGL_BLUE_SIZE, 8, EGL_ALPHA_SIZE, 8, EGL_DEPTH_SIZE, 24, EGL_NONE
    };
    const EGLint size[] = {EGL_WIDTH, width, EGL_HEIGHT, height, EGL_NONE};
    const EGLint version[] = {EGL_CONTEXT_MAJOR_VERSION, 3, EGL_CONTEXT_MINOR_VERSION, es ? 0 : 3, EGL_NONE};
    EGLConfig config;
    EGLint count = 0;
    if (EGL(eglInitialize)(display, NULL, NULL) && EGL(eglBindAPI)(es ? EGL_OPENGL_ES_API : EGL_OPENGL_API) &&
        EGL(eglChooseConfig)(display, attributes, &config, 1, &count) && count > 0) {
        surface = EGL(eglCreatePbufferSurface)(display, config, size);
        context = EGL(eglCreateContext)(display, config, EGL_NO_CONTEXT, version);
    }
    LOG("%dx%d, context %p, surface %p, error 0x%x", width, height, context, surface, EGL(eglGetError)());
    return context ? window : NULL;
}

// Without a display, GLFW turns the largest allowed height into the actual one
EXPORT void glfwSetWindowSizeLimits(Window *current, int minWidth, int minHeight, int maxWidth, int maxHeight) {
}

EXPORT void glfwMakeContextCurrent(Window *current) {
    EGLSurface target = current ? surface : EGL_NO_SURFACE;
    if (egl) EGL(eglMakeCurrent)(display, target, target, current ? context : EGL_NO_CONTEXT);
}

EXPORT Window *glfwGetCurrentContext(void) {
    return egl && EGL(eglGetCurrentContext)() ? window : NULL;
}

EXPORT void glfwSwapInterval(int interval) {
}

static char *shot;
static int frames;
static struct timespec start;

// Writes what is on the screen into a PPM file
static void saveShot(void) {
    GLint framebuffer = 0, buffer = 0, rowLength = 0;
    GL(glGetIntegerv)(GL_READ_FRAMEBUFFER_BINDING, &framebuffer);
    GL(glGetIntegerv)(GL_PIXEL_PACK_BUFFER_BINDING, &buffer);
    GL(glGetIntegerv)(GL_PACK_ROW_LENGTH, &rowLength);
    GL(glBindFramebuffer)(GL_READ_FRAMEBUFFER, 0);
    GL(glBindBuffer)(GL_PIXEL_PACK_BUFFER, 0);
    GL(glPixelStorei)(GL_PACK_ROW_LENGTH, 0);
    unsigned char *pixels = calloc(windowWidth * windowHeight, 4);
    GL(glReadPixels)(0, 0, windowWidth, windowHeight, GL_RGBA, GL_UNSIGNED_BYTE, pixels);
    GL(glPixelStorei)(GL_PACK_ROW_LENGTH, rowLength);
    GL(glBindBuffer)(GL_PIXEL_PACK_BUFFER, buffer);
    GL(glBindFramebuffer)(GL_READ_FRAMEBUFFER, framebuffer);

    FILE *file = fopen(shot, "wb");
    fprintf(file, "P6 %d %d 255\n", windowWidth, windowHeight);
    for (int y = windowHeight - 1; y >= 0; y--) {
        for (int x = 0; x < windowWidth; x++) fwrite(pixels + (y * windowWidth + x) * 4, 3, 1, file);
    }
    fclose(file);
    free(pixels);
    LOG("shot %s", shot);
    free(shot);
    shot = NULL;
}

EXPORT void glfwSwapBuffers(Window *current) {
    if (shot) saveShot();
    EGL(eglSwapBuffers)(display, surface);
    frames++;
}

EXPORT KeyCallback glfwSetKeyCallback(Window *current, KeyCallback callback) {
    keyCallback = callback;
    return REAL(glfwSetKeyCallback)(current, callback);
}

EXPORT CharCallback glfwSetCharCallback(Window *current, CharCallback callback) {
    charCallback = callback;
    return REAL(glfwSetCharCallback)(current, callback);
}

EXPORT ButtonCallback glfwSetMouseButtonCallback(Window *current, ButtonCallback callback) {
    buttonCallback = callback;
    return REAL(glfwSetMouseButtonCallback)(current, callback);
}

EXPORT PositionCallback glfwSetCursorPosCallback(Window *current, PositionCallback callback) {
    positionCallback = callback;
    return REAL(glfwSetCursorPosCallback)(current, callback);
}

static pthread_mutex_t mutex = PTHREAD_MUTEX_INITIALIZER;
static char *commands[256];
static int commandCount;

static void *readCommands(void *path) {
    char line[256];
    FILE *pipe = fopen(path, "r");
    while (pipe && fgets(line, sizeof(line), pipe)) {
        line[strcspn(line, "\n")] = 0;
        pthread_mutex_lock(&mutex);
        if (commandCount < 256) commands[commandCount++] = strdup(line);
        pthread_mutex_unlock(&mutex);
    }
    return NULL;
}

static void run(const char *line) {
    int code, down;
    double x, y;
    if (sscanf(line, "key %d %d", &code, &down) == 2) {
        keyCallback(window, code, 0, down, 0);
    } else if (sscanf(line, "button %d %d", &code, &down) == 2) {
        buttonCallback(window, code - 1, down, 0);  // the left one is 1 for run.py
    } else if (sscanf(line, "motion %lf %lf", &x, &y) == 2) {
        positionCallback(window, x, y);
    } else if (!strncmp(line, "text ", 5)) {
        for (const char *character = line + 5; *character; character++) charCallback(window, *character);
    } else if (!strncmp(line, "shot ", 5)) {
        shot = strdup(line + 5);
    } else if (!strcmp(line, "frames")) {
        // Since the last time
        struct timespec now;
        clock_gettime(CLOCK_MONOTONIC, &now);
        double seconds = now.tv_sec - start.tv_sec + (now.tv_nsec - start.tv_nsec) / 1e9;
        LOG("%.1f frames per second", frames / seconds);
        start = now;
        frames = 0;
    } else if (!strcmp(line, "close")) {
        glfwSetWindowShouldClose(window, 1);
    } else {
        LOG("unknown command: %s", line);
    }
}

static void runCommands(void) {
    static bool started;
    if (!started) {
        pthread_t thread;
        started = !pthread_create(&thread, NULL, readCommands, getenv("INPUT_PIPE"));
    }
    char *pending[256];
    pthread_mutex_lock(&mutex);
    int count = commandCount;
    memcpy(pending, commands, sizeof(pending));
    commandCount = 0;
    pthread_mutex_unlock(&mutex);
    for (int i = 0; i < count; i++) {
        run(pending[i]);
        free(pending[i]);
    }
}

EXPORT void glfwPollEvents(void) {
    runCommands();
    REAL(glfwPollEvents)();
}

EXPORT void glfwWaitEventsTimeout(double timeout) {
    runCommands();
    REAL(glfwWaitEventsTimeout)(timeout);
}
