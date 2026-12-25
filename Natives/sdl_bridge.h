// Minecraft 26.3 replaced GLFW with SDL 3. This connects the launcher to the SDL driver in Natives/sdl3.

#pragma once

#import <UIKit/UIKit.h>

// Whether the running game uses SDL. The input functions of input_bridge_v3.m look at this one.
extern BOOL isUsingSDL;

BOOL SDLBridge_isNeededBy(NSDictionary *metadata);
// Has to happen before the game loads SDL. allowVulkan is NO if the player has selected an OpenGL
// renderer. Returns what went wrong, or nil.
NSString *SDLBridge_connect(BOOL allowVulkan, NSString *gameDir);

// Any thread
void SDLBridge_sendKey(int glfwKey, BOOL down);
void SDLBridge_sendHardwareKey(UIKeyboardHIDUsage key, BOOL down);
void SDLBridge_sendChar(unichar character);
void SDLBridge_sendCursor(char event, CGFloat x, CGFloat y);
void SDLBridge_sendMouseButton(int glfwButton, BOOL down);
void SDLBridge_sendScroll(CGFloat x, CGFloat y);
void SDLBridge_surfaceChanged(void);
// Main thread. Returns once the game does not use the GPU any more, if active is NO.
void SDLBridge_prepareToLeave(void);
void SDLBridge_setActive(BOOL active);
