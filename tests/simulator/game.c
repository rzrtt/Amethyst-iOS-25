// Stands in for a game with GLFW, that is Minecraft 26.2 or older, because the GPU of the simulator can draw none of
// them. run.py loads this library into the launcher. It goes through the main loop like a game and writes down what
// happens there.

#include <dlfcn.h>
#include <pthread.h>
#include <stdbool.h>
#include <stdio.h>
#include <unistd.h>

#define KEY_W 87
#define LOG(...) (printf("[game] " __VA_ARGS__), putchar('\n'), fflush(stdout))

static void *app(const char *name) {
    return dlsym(RTLD_DEFAULT, name);
}

static void onKey(void *window, int key, int scancode, int action, int modifiers) {
    LOG("key %d %d", key, action);
}

static void onMouseButton(void *window, int button, int action, int modifiers) {
    LOG("mouse button %d %d", button, action);
}

static void *play(void *unused) {
    static signed char keys[318];
    void (*pumpEvents)(void *) = app("pojavPumpEvents");
    void (*rewindEvents)(void) = app("pojavRewindEvents");
    void (*sendKey)(int, int, int, int) = app("CallbackBridge_nativeSendKey");
    void (*sendMouseButton)(int, int, int) = app("CallbackBridge_nativeSendMouseButton");
    *(signed char **)app("keyDownBuffer") = keys;
    *(void **)app("GLFW_invoke_Key") = onKey;
    *(void **)app("GLFW_invoke_MouseButton") = onMouseButton;
    *(bool *)app("isUseStackQueueCall") = true;

    for (int round = 0;; round++) {
        pumpEvents(NULL);
        rewindEvents();
        if (round == 10) {
            // Still down when the app leaves the screen
            sendKey(KEY_W, 0, 1, 0);
            sendMouseButton(0, 1, 0);
        }
        if (round % 30 == 0) LOG("round %d", round);
        usleep(1000000 / 60);
    }
    return NULL;
}

__attribute__((constructor)) static void start(void) {
    pthread_t thread;
    pthread_create(&thread, NULL, play, NULL);
}
