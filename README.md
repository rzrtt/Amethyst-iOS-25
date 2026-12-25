# Amethyst iOS 25

Runs Minecraft: Java Edition on iPhone and iPad, up to version 26.4.1. This is a fork of
[catsruledogs/Amethyst-iOS-25](https://github.com/catsruledogs/Amethyst-iOS-25), which has been archived, and
of [Angel Aura Amethyst](https://github.com/AngelAuraMC/Amethyst-iOS). It is unofficial, so please don't
report problems with it to them.

## What is different here

- **Minecraft 26.3 and later start.** They need SDL 3, LWJGL 3.4 and preferably Vulkan. All of it is part of
  the app, see [Natives/sdl3](Natives/sdl3/README.md). Older versions keep the libraries they had.
- **Signing in with Microsoft no longer closes the app,** neither after a passkey nor if something goes wrong. The
  launcher then says what it was.
- **Voice chat mods no longer close the app** if they cannot use the microphone. The launcher tells what is
  missing: the setting in the launcher or the permission of iOS.
- Hardware keyboards don't type every character twice in Minecraft 26.1 and 26.2 any more.
- **Sodium draws blocks again** in Minecraft 26.2 with MobileGlues, and clouds are back as well. New chunks no longer make
  the game stutter.
- **Shader packs for Iris work** with MobileGlues, tested with Bliss. iOS only has OpenGL ES 3.0, so packs with compute
  shaders do not.
- **Switching to another app no longer closes the game** if it uses Vulkan. It stands still until you come back.

## Installing

Download the IPA from [Releases](../../releases) and sign it with the tool of your choice, for example
Feather. The app needs JIT, for example from StikDebug. It has the same bundle identifier as before, so it
replaces an installed version 2.1.3 and keeps worlds and accounts.

## Renderers

Minecraft 26.3 and later use Vulkan if the renderer is set to Auto or MoltenVK, and OpenGL with every other
one. If the device cannot do what the game wants from Vulkan, it goes on with OpenGL through MobileGlues.

## Building

On a Mac with Xcode 16, JDK 8 and `brew install make wget ldid`:

```sh
gmake package PLATFORM=2 SDKPATH="$(xcrun --sdk iphoneos --show-sdk-path)"
```

Everything that gets downloaded for it is pinned by checksum. Three tests play the real game without a device. The
first two run on Linux for every pull request:

- `tests/sdl3/run.py`: Minecraft 26.4.1 with the SDL driver, with and without Fabric, and with MobileGlues
- `tests/mobileglues/run.py`: Minecraft 26.2 with MobileGlues, whose picture has to look like the one of a real
  OpenGL, with and without Sodium, Iris and a shader pack
- `tests/simulator/run.py`: the finished app in the iPad simulator, until Minecraft 26.4.1 has loaded

## Third party components and their licenses
- [Caciocavallo](https://github.com/PojavLauncherTeam/caciocavallo): [GNU GPLv2 License](https://github.com/PojavLauncherTeam/caciocavallo/blob/master/LICENSE).
- [jsr305](https://code.google.com/p/jsr-305): [3-Clause BSD License](http://opensource.org/licenses/BSD-3-Clause).
- [Boardwalk](https://github.com/zhuowei/Boardwalk): [Apache 2.0 License](https://github.com/zhuowei/Boardwalk/blob/master/LICENSE) 
- [GL4ES](https://github.com/ptitSeb/gl4es) by @lunixbochs @ptitSeb: [MIT License](https://github.com/ptitSeb/gl4es/blob/master/LICENSE).
- [Mesa 3D Graphics Library](https://gitlab.freedesktop.org/mesa/mesa): [MIT License](https://docs.mesa3d.org/license.html).
- [MetalANGLE](https://github.com/khanhduytran0/metalangle) by @kakashidinho and ANGLE team: [BSD 2.0 License](https://github.com/kakashidinho/metalangle/blob/master/LICENSE).
- [MoltenVK](https://github.com/KhronosGroup/MoltenVK): [Apache 2.0 License](https://github.com/KhronosGroup/MoltenVK/blob/master/LICENSE).
- [openal-soft](https://github.com/kcat/openal-soft): [LGPLv2 License](https://github.com/kcat/openal-soft/blob/master/COPYING).
- [Azul Zulu JDK](https://www.azul.com/downloads/?package=jdk): [GNU GPLv2 License](https://openjdk.java.net/legal/gplv2+ce.html).
- [LWJGL3](https://github.com/PojavLauncherTeam/lwjgl3): [BSD-3 License](https://github.com/LWJGL/lwjgl3/blob/master/LICENSE.md).
- [LWJGLX](https://github.com/PojavLauncherTeam/lwjglx) (LWJGL2 API compatibility layer for LWJGL3): unknown license.
- [DBNumberedSlider](https://github.com/khanhduytran0/DBNumberedSlider): [Apache 2.0 License](https://github.com/immago/DBNumberedSlider/blob/master/LICENSE)
- [fishhook](https://github.com/khanhduytran0/fishhook): [BSD-3 License](https://github.com/facebook/fishhook/blob/main/LICENSE).
- [shaderc](https://github.com/khanhduytran0/shaderc) (used by Vulkan rendering mods): [Apache 2.0 License](https://github.com/google/shaderc/blob/main/LICENSE).
- [SDL](https://github.com/libsdl-org/SDL), altered: [zlib License](https://github.com/libsdl-org/SDL/blob/main/LICENSE.txt).
- [JNA](https://github.com/java-native-access/jna): [Apache 2.0 License](https://github.com/java-native-access/jna/blob/master/AL2.0) or LGPL 2.1.
- [FreeType](https://freetype.org): [FreeType License](https://gitlab.freedesktop.org/freetype/freetype/-/blob/master/docs/FTL.TXT).
- [NRFileManager](https://github.com/mozilla-mobile/firefox-ios/tree/b2f89ac40835c5988a1a3eb642982544e00f0f90/ThirdParty/NRFileManager): [MPL-2.0 License](https://www.mozilla.org/en-US/MPL/2.0)
- [AltKit](https://github.com/rileytestut/AltKit)
- [UnzipKit](https://github.com/abbeycode/UnzipKit): [BSD-2 License](https://github.com/abbeycode/UnzipKit/blob/master/LICENSE).
- [DyldDeNeuralyzer](https://github.com/xpn/DyldDeNeuralyzer): bypasses Library Validation for loading external runtime
- [LTW render](https://github.com/MojoLauncher/LTW.git): [LGPL-3.0 license](https://github.com/MojoLauncher/LTW/blob/master/LICENSE)
- Thanks to @Ynnyny, @DuyAnh662, @T1k-T1k and vibecodest, who helped with version 2.1.3.
- Ayan4k and Taylen27 showed in their forks that SDL 3 can work on iOS.
- Thanks to [MCHeads](https://mc-heads.net) for providing Minecraft avatars.
