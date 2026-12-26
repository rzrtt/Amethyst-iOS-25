import dev.isxander.sdl.*;
import java.nio.ByteBuffer;
import java.nio.file.*;
import java.util.*;
import java.util.concurrent.*;
import java.util.concurrent.atomic.*;

/** Uses SDL in the way Controlify does (SDLNativesLoader, SDLControllerBackend, SDL3GamepadDriver), without the game */
public class Probe {
    static native void pushOnMainThread(String library, int joystick, int count);
    static native String codeCache();

    static int failures;

    static void check(boolean ok, String text) {
        System.out.println((ok ? "ok    " : "FAIL  ") + text);
        if (!ok) failures++;
    }

    public static void main(String[] arguments) throws Throwable {
        System.out.println("os.name=" + System.getProperty("os.name") + " os.arch=" + System.getProperty("os.arch")
                + " java=" + System.getProperty("java.version") + " linker=" + java.lang.foreign.Linker.nativeLinker().getClass().getSimpleName());
        boolean hasHost = true;
        try {
            System.out.println("code cache: " + codeCache());
        } catch (UnsatisfiedLinkError e) {
            hasHost = false;
        }
        var loader = new dev.isxander.sdl.ffm.SdlFfmLoader();
        String bundled = System.getProperty("probe.bundled");
        if (bundled != null) {
            try {
                loader.create(Path.of(bundled));
                check(false, "the SDL for macOS was loaded, so it cannot be told how Controlify goes on without it");
            } catch (Exception e) {  // like SDLNativesLoader.loadFromInputStream
                check(true, "the bundled SDL is refused: " + e);
            }
        }
        Sdl sdl = loader.create();  // like SDLNativesLoader.loadFromSystem
        check(true, "loaded SDL " + sdl.version().SDL_GetVersion() + ", the classes are for " + sdl.version().SDL_GetJavaBindingsVersion());

        sdl.hints().SDL_SetHint(SdlHints.SDL_HINT_JOYSTICK_ALLOW_BACKGROUND_EVENTS, "1");
        boolean started = sdl.init().SDL_Init(SdlInit.SDL_INIT_JOYSTICK | SdlInit.SDL_INIT_GAMEPAD | SdlInit.SDL_INIT_EVENTS);
        check(started, "SDL_Init: " + sdl.error().SDL_GetError());
        if (!started) System.exit(1);
        System.out.println("      audio: " + sdl.init().SDL_InitSubSystem(SdlInit.SDL_INIT_AUDIO) + " " + sdl.error().SDL_GetError());

        var events = new ConcurrentLinkedQueue<SdlEvent>();
        var calls = new AtomicLong();
        Set<String> threads = ConcurrentHashMap.newKeySet();
        SdlCallbacks.EventFilter watch = (userdata, event) -> {
            calls.incrementAndGet();
            threads.add(Thread.currentThread().getName());
            if (event.type() >= SdlEvents.SDL_EVENT_JOYSTICK_AXIS_MOTION && event.type() <= SdlEvents.SDL_EVENT_GAMEPAD_CAPSENSE_RELEASE) events.offer(event);
            return true;
        };
        check(sdl.events().SDL_AddEventWatch(watch, SdlPointer.NULL), "SDL_AddEventWatch");

        byte[] mappings = Files.readAllBytes(Path.of(System.getProperty("probe.mappings")));
        ByteBuffer buffer = ByteBuffer.allocateDirect(mappings.length).put(mappings).flip();
        int added = sdl.gamepad().SDL_AddGamepadMappingsFromIO(sdl.ioStream().SDL_IOFromConstMem(buffer), true);
        check(added >= 0, "gamepad mappings for this system: " + added);

        var rumble = new AtomicInteger();
        var updates = new AtomicLong();
        SdlJoystickId id = sdl.joystick().SDL_AttachVirtualJoystick(new SdlVirtualJoystickDesc(SdlJoystick.SDL_JOYSTICK_TYPE_GAMEPAD,
                0x45e, 0x2ff, 6, 15, 0, 0, 0x7fff, 0x3f, "Virtual Xbox Controller", new SdlVirtualJoystickTouchpadDesc[0],
                new SdlVirtualJoystickSensorDesc[0], SdlPointer.NULL, u -> updates.incrementAndGet(), (u, p) -> {},
                (u, low, high) -> { rumble.set(low & 0xffff); return true; }, (u, l, r) -> true, (u, r, g, b) -> true, (u, e) -> true,
                (u, on) -> true, u -> {}));
        check(id.value() != 0, "virtual controller " + id + " " + sdl.error().SDL_GetError());
        sdl.events().SDL_PumpEvents();
        check(Arrays.asList(sdl.joystick().SDL_GetJoysticks()).contains(id), "SDL_GetJoysticks: " + Arrays.toString(sdl.joystick().SDL_GetJoysticks()));
        check(sdl.gamepad().SDL_IsGamepad(id), "SDL_IsGamepad");
        check((sdl.joystick().SDL_GetJoystickVendorForID(id) & 0xffff) == 0x45e, "vendor");
        SdlGamepadHandle pad = sdl.gamepad().SDL_OpenGamepad(id);
        check(!pad.isNull(), "SDL_OpenGamepad " + sdl.error().SDL_GetError());

        // The constructor of SDL3GamepadDriver
        var properties = sdl.gamepad().SDL_GetGamepadProperties(pad);
        System.out.println("      name=" + sdl.gamepad().SDL_GetGamepadName(pad) + " guid=" + sdl.guid().SDL_GUIDToString(sdl.gamepad().SDL_GetGamepadGUIDForID(id))
                + " serial=" + sdl.gamepad().SDL_GetGamepadSerial(pad) + " connection=" + sdl.gamepad().SDL_GetGamepadConnectionState(pad)
                + " power=" + sdl.gamepad().SDL_GetGamepadPowerInfo(pad, new SdlRefs.IntRef()) + " touchpads=" + sdl.gamepad().SDL_GetNumGamepadTouchpads(pad)
                + " gyro=" + sdl.gamepad().SDL_GamepadHasSensor(pad, SdlGamepad.SDL_SENSOR_GYRO));
        check(sdl.properties().SDL_GetBooleanProperty(properties, SdlProperties.SDL_PROP_GAMEPAD_CAP_RUMBLE_BOOLEAN, false), "can rumble");
        int buttons = 0, axes = 0, capsense = 0;
        for (int i = 0; i < SdlGamepad.SDL_GAMEPAD_BUTTON_COUNT; i++) if (sdl.gamepad().SDL_GamepadHasButton(pad, i)) buttons++;
        for (int i = 0; i < SdlGamepad.SDL_GAMEPAD_AXIS_COUNT; i++) if (sdl.gamepad().SDL_GamepadHasAxis(pad, i)) axes++;
        for (int i = 0; i < SdlGamepad.SDL_GAMEPAD_CAPSENSE_COUNT; i++) if (sdl.gamepad().SDL_GamepadHasCapSense(pad, i)) capsense++;
        check(buttons == 15 && axes == 6 && capsense == 0, buttons + " buttons, " + axes + " axes, " + capsense + " touch sensors");

        SdlJoystickHandle stick = sdl.gamepad().SDL_GetGamepadJoystick(pad);
        events.clear();
        sdl.joystick().SDL_SetJoystickVirtualButton(stick, 0, true);
        sdl.joystick().SDL_SetJoystickVirtualAxis(stick, 0, (short) 12345);
        sdl.events().SDL_PumpEvents();
        boolean button = false, axis = false;
        for (SdlEvent event : events) {
            if (event.data() instanceof SdlEvent.GamepadButton data) button |= data.toString().contains("button=0") && data.toString().contains("down=true");
            if (event.data() instanceof SdlEvent.GamepadAxis data) axis |= data.toString().contains("value=12345");
        }
        check(button && axis, "callback with button A and the left stick: " + events.stream().map(e -> String.valueOf(e.data())).toList());
        check(sdl.gamepad().SDL_GetGamepadAxis(pad, 0) == 12345 && sdl.gamepad().SDL_GetGamepadButton(pad, 0), "polled values");
        check(sdl.gamepad().SDL_RumbleGamepad(pad, (short) 0x7fff, (short) 0x1000, 1000) && rumble.get() == 0x7fff, "rumble arrives: " + rumble.get());

        // Long enough for both compilers, with garbage collections in between
        long start = System.nanoTime();
        long before = calls.get(), wrong = 0;
        int rounds = 150_000;
        for (int i = 1; i <= rounds; i++) {
            short value = (short) (i % 32000 + 1);
            sdl.joystick().SDL_SetJoystickVirtualAxis(stick, 1, value);
            sdl.events().SDL_PumpEvents();
            if (sdl.gamepad().SDL_GetGamepadAxis(pad, 1) != value) wrong++;
            boolean arrived = false;
            for (SdlEvent event; (event = events.poll()) != null; ) arrived |= event.data() instanceof SdlEvent.GamepadAxis;
            if (!arrived) wrong++;
            sdl.events().SDL_FlushEvents(SdlEvents.SDL_EVENT_JOYSTICK_AXIS_MOTION, SdlEvents.SDL_EVENT_GAMEPAD_CAPSENSE_RELEASE);
            if (i % 30_000 == 0) System.gc();
        }
        check(wrong == 0, rounds + " frames, " + (calls.get() - before) + " callbacks, " + wrong + " wrong, "
                + (System.nanoTime() - start) / rounds / 1000 + " µs each, " + updates.get() + " updates");

        // iOS reports controllers on the main thread, which Java has never seen before
        if (hasHost) {
            events.clear();
            threads.clear();
            pushOnMainThread(System.getProperty("dev.isxander.sdl.library"), id.value(), 1000);
            long end = System.nanoTime() + 20_000_000_000L;
            while (events.size() < 1000 && System.nanoTime() < end) Thread.sleep(20);
            check(events.size() == 1000, events.size() + " callbacks from the main thread, seen as " + threads);
        }

        // Turning it off and on again frees the generated code
        for (int i = 0; i < 200; i++) {
            var hits = new AtomicInteger();
            SdlCallbacks.EventFilter other = (u, e) -> { hits.incrementAndGet(); return true; };
            sdl.events().SDL_AddEventWatch(other, SdlPointer.NULL);
            sdl.joystick().SDL_SetJoystickVirtualAxis(stick, 2, (short) (i + 1));
            sdl.events().SDL_PumpEvents();
            sdl.events().SDL_RemoveEventWatch(other, SdlPointer.NULL);
            if (hits.get() == 0) wrong++;
        }
        System.gc();
        check(wrong == 0, "200 more callbacks added and removed");
        if (hasHost) System.out.println("code cache: " + codeCache());

        sdl.gamepad().SDL_CloseGamepad(pad);
        sdl.joystick().SDL_DetachVirtualJoystick(id);
        sdl.events().SDL_PumpEvents();
        check(events.stream().anyMatch(e -> e.type() == SdlEvents.SDL_EVENT_JOYSTICK_REMOVED), "the controller is reported as removed");
        sdl.events().SDL_RemoveEventWatch(watch, SdlPointer.NULL);
        System.out.println(failures == 0 ? "PASSED" : failures + " FAILED");
        System.out.flush();
        System.exit(failures == 0 ? 0 : 1);
    }
}
