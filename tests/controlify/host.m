// Starts Java like the launcher does: on a thread of its own, while the main thread belongs to iOS.
// Also plays the part of the JIT script (UniversalJIT26.js), which hands out the executable memory.
#import <Foundation/Foundation.h>
#include <dlfcn.h>
#include <jni.h>
#include <mach/mach.h>
#include <pthread.h>
#include <signal.h>
#include <sys/mman.h>
#include <sys/ucontext.h>

static int argumentCount;
static char **arguments;
static void *code;
static size_t codeSize;

static void on_breakpoint(int signal, siginfo_t *info, void *context) {
    _STRUCT_ARM_THREAD_STATE64 *state = &((ucontext_t *)context)->uc_mcontext->__ss;
    uint64_t pc = arm_thread_state64_get_pc(*state);
    if (*(uint32_t *)pc != 0xd4200d20) {  // brk #0x69
        struct sigaction standard = {.sa_handler = SIG_DFL};
        sigaction(SIGTRAP, &standard, NULL);
        return;
    }
    codeSize = state->__x[0];
    code = mmap(NULL, codeSize, PROT_READ | PROT_EXEC, MAP_PRIVATE | MAP_ANON, -1, 0);
    state->__x[0] = code == MAP_FAILED ? 0 : (uint64_t)code;
    arm_thread_state64_set_pc_fptr(*state, (void *)(pc + 4));
}

static jstring code_cache(JNIEnv *env, jclass class) {
    if (!code) return (*env)->NewStringUTF(env, "one mapping, managed by Java");
    char text[200];
    vm_address_t address = (vm_address_t)code;
    vm_size_t size = 0;
    vm_region_basic_info_data_64_t region;
    mach_msg_type_number_t count = VM_REGION_BASIC_INFO_COUNT_64;
    mach_port_t object;
    vm_region_64(mach_task_self(), &address, &size, VM_REGION_BASIC_INFO_64, (vm_region_info_t)&region, &count, &object);
    snprintf(text, sizeof(text), "mirrored, %zu MB at %p, %s%s%s", codeSize >> 20, code, region.protection & VM_PROT_READ ? "r" : "-",
             region.protection & VM_PROT_WRITE ? "w" : "-", region.protection & VM_PROT_EXECUTE ? "x" : "-");
    return (*env)->NewStringUTF(env, text);
}

static void push_on_main_thread(JNIEnv *env, jclass class, jstring library, jint joystick, jint count) {
    const char *path = (*env)->GetStringUTFChars(env, library, NULL);
    bool (*push)(void *) = dlsym(dlopen(path, RTLD_NOW), "SDL_PushEvent");
    (*env)->ReleaseStringUTFChars(env, library, path);
    dispatch_async(dispatch_get_main_queue(), ^{
        printf("      main thread: %d, stack %zu KB\n", pthread_main_np(), pthread_get_stacksize_np(pthread_self()) >> 10);
        for (int i = 0; i < count; i++) {
            union {
                struct { uint32_t type, reserved; uint64_t timestamp; uint32_t which; uint8_t axis, padding[3]; int16_t value; } axis;
                uint8_t size[128];
            } event = {.axis = {.type = 0x600, .which = (uint32_t)joystick, .axis = 3, .value = (int16_t)i}};
            push(&event);
        }
    });
}

static void *run_java(void *unused) {
    JavaVMOption options[64];
    int count = 0, i = 2;
    for (; i < argumentCount && strcmp(arguments[i], "--"); i++) options[count++] = (JavaVMOption){.optionString = arguments[i]};
    void *library = dlopen(arguments[1], RTLD_NOW | RTLD_GLOBAL);
    if (!library) { printf("FAIL  libjvm: %s\n", dlerror()); exit(2); }
    jint (*create)(JavaVM **, void **, void *) = dlsym(library, "JNI_CreateJavaVM");
    JavaVMInitArgs init = {.version = JNI_VERSION_10, .nOptions = count, .options = options};
    JavaVM *vm;
    JNIEnv *env;
    jint result = create(&vm, (void **)&env, &init);
    if (result) { printf("FAIL  JNI_CreateJavaVM: %d\n", result); exit(2); }
    jclass class = (*env)->FindClass(env, "Probe");
    if (class) {
        JNINativeMethod methods[] = {
            {"codeCache", "()Ljava/lang/String;", code_cache},
            {"pushOnMainThread", "(Ljava/lang/String;II)V", push_on_main_thread},
        };
        (*env)->RegisterNatives(env, class, methods, 2);
        jmethodID method = (*env)->GetStaticMethodID(env, class, "main", "([Ljava/lang/String;)V");
        (*env)->CallStaticVoidMethod(env, class, method, (*env)->NewObjectArray(env, 0, (*env)->FindClass(env, "java/lang/String"), NULL));
    }
    if ((*env)->ExceptionCheck(env)) (*env)->ExceptionDescribe(env);
    fflush(NULL);
    exit(3);
}

int main(int argc, char **argv) {
    argumentCount = argc;
    arguments = argv;
    setvbuf(stdout, NULL, _IOLBF, 0);
    struct sigaction action = {.sa_sigaction = on_breakpoint, .sa_flags = SA_SIGINFO};
    sigaction(SIGTRAP, &action, NULL);
    pthread_attr_t attributes;
    pthread_attr_init(&attributes);
    pthread_attr_setstacksize(&attributes, 8 << 20);
    pthread_t thread;
    pthread_create(&thread, &attributes, run_java, NULL);
    [NSTimer scheduledTimerWithTimeInterval:1 repeats:YES block:^(NSTimer *timer) {}];
    CFRunLoopRun();
}
