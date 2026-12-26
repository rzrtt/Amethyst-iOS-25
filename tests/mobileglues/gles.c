// OpenGL ES for MobileGlues in run.py: ANGLE with a software renderer, reduced to what the ANGLE in the app offers on an
// iPad, which is version 3.0 without the extensions below. MobileGlues finds this library as libEGL.so and
// libGLESv3.so, everything that is not in here comes from ANGLE.
//
// The errors of OpenGL go into the log, nobody else looks at them.

#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdbool.h>
#include <stdio.h>
#include <string.h>

#include <EGL/egl.h>
#include <EGL/eglext.h>
#include <GLES3/gl3.h>

#define EXPORT __attribute__((visibility("default")))
#define LOG(...) (printf("[ANGLE] " __VA_ARGS__), putchar('\n'), fflush(stdout))

// Both are loaded already, this library depends on them
#define EGL(name) ((__typeof__(&name))dlsym(dlopen("libAGL.so", RTLD_NOW), #name))
#define GL(name) ((__typeof__(&name))dlsym(dlopen("libGLESv2.so", RTLD_NOW), #name))

// eglext_angle.h
#define EGL_PLATFORM_ANGLE_ANGLE 0x3202
#define EGL_PLATFORM_ANGLE_TYPE_ANGLE 0x3203
#define EGL_PLATFORM_ANGLE_TYPE_VULKAN_ANGLE 0x3450
#define EGL_PLATFORM_ANGLE_DEVICE_TYPE_ANGLE 0x3209
#define EGL_PLATFORM_ANGLE_DEVICE_TYPE_SWIFTSHADER_ANGLE 0x3487
#define EGL_PLATFORM_ANGLE_NATIVE_PLATFORM_TYPE_ANGLE 0x348F
#define EGL_PLATFORM_VULKAN_DISPLAY_MODE_HEADLESS_ANGLE 0x34A5
#define EGL_CONTEXT_OPENGL_BACKWARDS_COMPATIBLE_ANGLE 0x3483

// GL_KHR_debug
#define GL_DEBUG_OUTPUT_KHR 0x92E0
#define GL_DEBUG_TYPE_ERROR_KHR 0x824C
typedef void (*DebugCallback)(GLenum source, GLenum type, GLuint id, GLenum severity, GLsizei length,
                              const GLchar *message, const void *user);
void glDebugMessageCallbackKHR(DebugCallback callback, const void *user);

EXPORT EGLDisplay eglGetDisplay(EGLNativeDisplayType id) {
    static const EGLint attributes[] = {
        EGL_PLATFORM_ANGLE_TYPE_ANGLE, EGL_PLATFORM_ANGLE_TYPE_VULKAN_ANGLE,
        EGL_PLATFORM_ANGLE_DEVICE_TYPE_ANGLE, EGL_PLATFORM_ANGLE_DEVICE_TYPE_SWIFTSHADER_ANGLE,
        EGL_PLATFORM_ANGLE_NATIVE_PLATFORM_TYPE_ANGLE, EGL_PLATFORM_VULKAN_DISPLAY_MODE_HEADLESS_ANGLE, EGL_NONE
    };
    PFNEGLGETPLATFORMDISPLAYEXTPROC getDisplay =
        (PFNEGLGETPLATFORMDISPLAYEXTPROC)EGL(eglGetProcAddress)("eglGetPlatformDisplayEXT");
    EGLDisplay display = getDisplay(EGL_PLATFORM_ANGLE_ANGLE, (void *)EGL_DEFAULT_DISPLAY, attributes);
    if (!display) LOG("no display, error 0x%x", EGL(eglGetError)());
    return display;
}

EXPORT EGLContext eglCreateContext(EGLDisplay display, EGLConfig config, EGLContext share, const EGLint *attributes) {
    static const EGLint version[] = {
        EGL_CONTEXT_MAJOR_VERSION, 3, EGL_CONTEXT_MINOR_VERSION, 0,
        EGL_CONTEXT_OPENGL_BACKWARDS_COMPATIBLE_ANGLE, EGL_FALSE, EGL_NONE
    };
    return EGL(eglCreateContext)(display, config, share, version);
}

static void report(GLenum source, GLenum type, GLuint id, GLenum severity, GLsizei length, const GLchar *message,
                   const void *user) {
    static struct {
        char text[256];
        int count;
    } errors[64];
    if (type != GL_DEBUG_TYPE_ERROR_KHR) return;
    int i = 0;
    while (i < 63 && errors[i].count && strncmp(errors[i].text, message, 255)) i++;
    if (!errors[i].count) strncpy(errors[i].text, message, 255);
    // The first, tenth, hundredth ...
    int count = ++errors[i].count;
    while (count % 10 == 0) count /= 10;
    if (count == 1) LOG("error 0x%x, %d times: %s", id, errors[i].count, message);
}

EXPORT EGLBoolean eglMakeCurrent(EGLDisplay display, EGLSurface draw, EGLSurface read, EGLContext context) {
    EGLBoolean result = EGL(eglMakeCurrent)(display, draw, read, context);
    if (result && context) {
        GL(glEnable)(GL_DEBUG_OUTPUT_KHR);
        GL(glDebugMessageCallbackKHR)(report, NULL);
    }
    return result;
}

// Metal takes a flat value from the first corner of a triangle. As long as OpenGL wants the last one, the ANGLE on an iPad
// copies the indices of every draw, and a shader pack uses up the memory with that. So MobileGlues has to ask for the first
// one. The ANGLE in here cannot switch, run.py makes it take the first one all the time.
#define GL_FIRST_VERTEX_CONVENTION_ANGLE 0x8E4D

static GLenum flatCorner;
static bool flatShaders[4096], flatPrograms[4096];

EXPORT void glProvokingVertexANGLE(GLenum corner) {
    flatCorner = corner;
}

EXPORT void glShaderSource(GLuint shader, GLsizei count, const GLchar *const *source, const GLint *length) {
    for (int i = 0; i < count && shader < 4096; i++) flatShaders[shader] |= strstr(source[i], "flat out ") != NULL;
    GL(glShaderSource)(shader, count, source, length);
}

EXPORT void glAttachShader(GLuint program, GLuint shader) {
    if (program < 4096 && shader < 4096) flatPrograms[program] |= flatShaders[shader];
    GL(glAttachShader)(program, shader);
}

EXPORT void glUseProgram(GLuint program) {
    static __typeof__(&glUseProgram) real;
    if (!real) real = GL(glUseProgram);
    real(program);
    if (program < 4096 && flatPrograms[program] && flatCorner != GL_FIRST_VERTEX_CONVENTION_ANGLE) {
        report(0, GL_DEBUG_TYPE_ERROR_KHR, 0, 0, 0, "flat values from the last corner", NULL);
    }
}

// Metal refuses a shader that reads signed numbers where the buffer has unsigned ones or the other way round, and the draw is
// missing. OpenGL allows that, so this has to be found here. The first draws of a program are enough for it.
static void checkAttributes(void) {
    static __typeof__(&glGetIntegerv) getInteger;
    static int draws[4096];
    GLint program = 0, count = 0;
    if (!getInteger) getInteger = GL(glGetIntegerv);
    getInteger(GL_CURRENT_PROGRAM, &program);
    if (!program || program >= 4096 || draws[program]++ >= 20) return;
    GL(glGetProgramiv)(program, GL_ACTIVE_ATTRIBUTES, &count);
    for (int i = 0; i < count; i++) {
        char name[128], text[256];
        GLint size, enabled = 0, type = 0;
        GLenum kind;
        GL(glGetActiveAttrib)(program, i, sizeof(name), NULL, &size, &kind, name);
        const bool isSigned = kind == GL_INT || (kind >= GL_INT_VEC2 && kind <= GL_INT_VEC4);
        const bool isUnsigned = kind == GL_UNSIGNED_INT || (kind >= GL_UNSIGNED_INT_VEC2 && kind <= GL_UNSIGNED_INT_VEC4);
        const GLint place = GL(glGetAttribLocation)(program, name);
        if (place < 0 || (!isSigned && !isUnsigned)) continue;
        GL(glGetVertexAttribiv)(place, GL_VERTEX_ATTRIB_ARRAY_ENABLED, &enabled);
        GL(glGetVertexAttribiv)(place, GL_VERTEX_ATTRIB_ARRAY_TYPE, &type);
        if (enabled && isSigned != (type == GL_BYTE || type == GL_SHORT || type == GL_INT)) {
            snprintf(text, sizeof(text), "the shader reads %s with the wrong sign, Metal would draw nothing", name);
            report(0, GL_DEBUG_TYPE_ERROR_KHR, 0, 0, 0, text, NULL);
        }
    }
}

#define DRAW(name, parameters, arguments) \
    EXPORT void name parameters { \
        static __typeof__(&name) real; \
        if (!real) real = GL(name); \
        checkAttributes(); \
        real arguments; \
    }

void glDrawElementsInstancedBaseVertex(GLenum mode, GLsizei count, GLenum type, const void *indices, GLsizei instances, GLint base);
DRAW(glDrawElementsInstancedBaseVertex, (GLenum mode, GLsizei count, GLenum type, const void *indices, GLsizei instances, GLint base),
     (mode, count, type, indices, instances, base))
DRAW(glDrawElementsInstanced, (GLenum mode, GLsizei count, GLenum type, const void *indices, GLsizei instances),
     (mode, count, type, indices, instances))
DRAW(glDrawElements, (GLenum mode, GLsizei count, GLenum type, const void *indices), (mode, count, type, indices))
DRAW(glDrawArraysInstanced, (GLenum mode, GLint first, GLsizei count, GLsizei instances), (mode, first, count, instances))
DRAW(glDrawArrays, (GLenum mode, GLint first, GLsizei count), (mode, first, count))

static const char *extensions[1024];

static int countExtensions(void) {
    static const char *const missing[] = {
        "GL_EXT_buffer_storage", "GL_EXT_draw_elements_base_vertex", "GL_OES_draw_elements_base_vertex",
        "GL_EXT_multi_draw_indirect"
    };
    static int count;
    if (count) return count;
    GLint all = 0;
    GL(glGetIntegerv)(GL_NUM_EXTENSIONS, &all);
    for (int i = 0; i < all && count < 1023; i++) {
        const char *name = (const char *)GL(glGetStringi)(GL_EXTENSIONS, i);
        bool keep = true;
        for (size_t j = 0; j < sizeof(missing) / sizeof(*missing); j++) keep &= strcmp(name, missing[j]) != 0;
        if (keep) extensions[count++] = name;
    }
    extensions[count++] = "GL_ANGLE_provoking_vertex";
    return count;
}

EXPORT void glGetIntegerv(GLenum name, GLint *value) {
    static __typeof__(&glGetIntegerv) real;
    if (!real) real = GL(glGetIntegerv);
    if (name == GL_NUM_EXTENSIONS) {
        *value = countExtensions();
    } else {
        real(name, value);
    }
}

EXPORT const GLubyte *glGetStringi(GLenum name, GLuint index) {
    if (name != GL_EXTENSIONS) return GL(glGetStringi)(name, index);
    return index < countExtensions() ? (const GLubyte *)extensions[index] : NULL;
}
