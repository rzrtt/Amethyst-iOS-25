// Takes the place of libMoltenVK.dylib in the simulator. Its GPU lacks some functions that every device since the A9 has and that the
// game asks for: draws cannot start at another vertex or instance than the first. This library claims that they can and moves the
// buffers instead. Draws that get their numbers from a buffer are missing, which is most of the world.
//
// This is enough for the game to load and to run, but the screen stays black. Probably because the simulator only takes
// buffers at multiples of 256 bytes (see mtlBufferAlignment in MoltenVK).
//
// On Linux it does the same with libvulkan.so.1, to try it with a GPU that can do everything.

#define VK_NO_PROTOTYPES
#include <dlfcn.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <vulkan/vulkan.h>

#ifdef __APPLE__
#define LIBRARY "@loader_path/libMoltenVK-real.dylib"
#else
#define LIBRARY "libvulkan.so.1"
#endif
#define BINDINGS 16

#define FUNCTIONS(DO) \
    DO(vkGetDeviceProcAddr) DO(vkGetPhysicalDeviceFeatures2) DO(vkCreateDevice) DO(vkCreateGraphicsPipelines) DO(vkCmdBindPipeline) \
    DO(vkCmdBindVertexBuffers) DO(vkCmdDraw) DO(vkCmdDrawIndexed) DO(vkCmdDrawIndirect) DO(vkCmdDrawIndexedIndirect)
#define DECLARE(name) static PFN_##name real_##name;
FUNCTIONS(DECLARE)

typedef struct {
    VkPipeline pipeline;
    uint32_t stride[BINDINGS];
    bool perInstance[BINDINGS];
} Layout;

typedef struct {
    VkCommandBuffer commands;
    const Layout *layout;
    VkBuffer buffers[BINDINGS];
    VkDeviceSize offsets[BINDINGS];
} State;

static Layout layouts[4096]; // the game records everything on one thread
static State states[1024];
static size_t layoutCount;
static bool limited;

static PFN_vkVoidFunction replace(const char *name, PFN_vkVoidFunction function);

static PFN_vkVoidFunction my_vkGetDeviceProcAddr(VkDevice device, const char *name) {
    return replace(name, real_vkGetDeviceProcAddr(device, name));
}

static void my_vkGetPhysicalDeviceFeatures2(VkPhysicalDevice gpu, VkPhysicalDeviceFeatures2 *features) {
    real_vkGetPhysicalDeviceFeatures2(gpu, features);
    if (!features->features.drawIndirectFirstInstance) {
        limited = true;
        features->features.drawIndirectFirstInstance = VK_TRUE;
    }
}

static VkResult my_vkCreateDevice(VkPhysicalDevice gpu, const VkDeviceCreateInfo *info, const VkAllocationCallbacks *allocator, VkDevice *device) {
    VkPhysicalDeviceFeatures *features = (VkPhysicalDeviceFeatures *)info->pEnabledFeatures;
    for (VkBaseOutStructure *next = (VkBaseOutStructure *)info->pNext; next; next = next->pNext) {
        if (next->sType == VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_FEATURES_2) {
            features = &((VkPhysicalDeviceFeatures2 *)next)->features;
        }
    }
    const VkBool32 wanted = features ? features->drawIndirectFirstInstance : VK_FALSE;
    if (wanted && limited) features->drawIndirectFirstInstance = VK_FALSE;
    const VkResult result = real_vkCreateDevice(gpu, info, allocator, device);
    if (wanted) features->drawIndirectFirstInstance = wanted;
    printf("[gpu] Created the device: %d%s\n", result, limited ? ", without draws from buffers" : "");
    fflush(stdout);
    return result;
}

static VkResult my_vkCreateGraphicsPipelines(VkDevice device, VkPipelineCache cache, uint32_t count, const VkGraphicsPipelineCreateInfo *infos,
                                             const VkAllocationCallbacks *allocator, VkPipeline *pipelines) {
    const VkResult result = real_vkCreateGraphicsPipelines(device, cache, count, infos, allocator, pipelines);
    for (uint32_t i = 0; i < count; i++) {
        size_t place = 0;
        while (place < layoutCount && layouts[place].pipeline != pipelines[i]) place++;
        if (place == sizeof(layouts) / sizeof(*layouts)) abort();
        if (place == layoutCount) layoutCount++;
        Layout *layout = &layouts[place];
        memset(layout, 0, sizeof(*layout));
        layout->pipeline = pipelines[i];
        const VkPipelineVertexInputStateCreateInfo *input = infos[i].pVertexInputState;
        for (uint32_t j = 0; input && j < input->vertexBindingDescriptionCount; j++) {
            const VkVertexInputBindingDescription *binding = &input->pVertexBindingDescriptions[j];
            if (binding->binding >= BINDINGS) abort();
            layout->stride[binding->binding] = binding->stride;
            layout->perInstance[binding->binding] = binding->inputRate == VK_VERTEX_INPUT_RATE_INSTANCE;
        }
    }
    return result;
}

static State *stateOf(VkCommandBuffer commands) {
    for (size_t i = 0; i < sizeof(states) / sizeof(*states); i++) {
        if (!states[i].commands) states[i].commands = commands;
        if (states[i].commands == commands) return &states[i];
    }
    abort();
}

static void my_vkCmdBindPipeline(VkCommandBuffer commands, VkPipelineBindPoint point, VkPipeline pipeline) {
    State *state = stateOf(commands);
    state->layout = NULL;
    for (size_t i = 0; i < layoutCount && !state->layout; i++) {
        if (layouts[i].pipeline == pipeline) state->layout = &layouts[i];
    }
    real_vkCmdBindPipeline(commands, point, pipeline);
}

static void my_vkCmdBindVertexBuffers(VkCommandBuffer commands, uint32_t first, uint32_t count, const VkBuffer *buffers, const VkDeviceSize *offsets) {
    State *state = stateOf(commands);
    for (uint32_t i = 0; i < count && first + i < BINDINGS; i++) {
        state->buffers[first + i] = buffers[i];
        state->offsets[first + i] = offsets[i];
    }
    real_vkCmdBindVertexBuffers(commands, first, count, buffers, offsets);
}

// Zero for both moves the buffers back
static void moveBuffers(const State *state, int64_t firstVertex, int64_t firstInstance) {
    for (uint32_t i = 0; state->layout && i < BINDINGS; i++) {
        if (state->buffers[i] && state->layout->stride[i]) {
            const VkDeviceSize offset = state->offsets[i] + (state->layout->perInstance[i] ? firstInstance : firstVertex) * state->layout->stride[i];
            real_vkCmdBindVertexBuffers(state->commands, i, 1, &state->buffers[i], &offset);
        }
    }
}

static void my_vkCmdDraw(VkCommandBuffer commands, uint32_t vertices, uint32_t instances, uint32_t firstVertex, uint32_t firstInstance) {
    const State *state = stateOf(commands);
    if (firstInstance) moveBuffers(state, 0, firstInstance);
    real_vkCmdDraw(commands, vertices, instances, firstVertex, 0);
    if (firstInstance) moveBuffers(state, 0, 0);
}

static void my_vkCmdDrawIndexed(VkCommandBuffer commands, uint32_t indices, uint32_t instances, uint32_t firstIndex, int32_t firstVertex, uint32_t firstInstance) {
    const State *state = stateOf(commands);
    if (firstVertex || firstInstance) moveBuffers(state, firstVertex, firstInstance);
    real_vkCmdDrawIndexed(commands, indices, instances, firstIndex, 0, 0);
    if (firstVertex || firstInstance) moveBuffers(state, 0, 0);
}

static void my_vkCmdDrawIndirect(VkCommandBuffer commands, VkBuffer buffer, VkDeviceSize offset, uint32_t count, uint32_t stride) {
    if (!limited) real_vkCmdDrawIndirect(commands, buffer, offset, count, stride);
}

static void my_vkCmdDrawIndexedIndirect(VkCommandBuffer commands, VkBuffer buffer, VkDeviceSize offset, uint32_t count, uint32_t stride) {
    if (!limited) real_vkCmdDrawIndexedIndirect(commands, buffer, offset, count, stride);
}

static PFN_vkVoidFunction replace(const char *name, PFN_vkVoidFunction function) {
#define REPLACE(replaced) \
    if (function && !strcmp(name, #replaced)) { \
        real_##replaced = (PFN_##replaced)function; \
        return (PFN_vkVoidFunction)my_##replaced; \
    }
    FUNCTIONS(REPLACE)
    return function;
}

__attribute__((visibility("default"))) PFN_vkVoidFunction vkGetInstanceProcAddr(VkInstance instance, const char *name) {
    static PFN_vkGetInstanceProcAddr real;
    if (!real) {
        void *library = dlopen(LIBRARY, RTLD_NOW | RTLD_LOCAL);
        if (!library) {
            printf("[gpu] %s\n", dlerror());
            fflush(stdout);
            return NULL;
        }
        real = (PFN_vkGetInstanceProcAddr)dlsym(library, "vkGetInstanceProcAddr");
    }
    if (!strcmp(name, "vkGetInstanceProcAddr")) return (PFN_vkVoidFunction)vkGetInstanceProcAddr;
    return replace(name, real(instance, name));
}
