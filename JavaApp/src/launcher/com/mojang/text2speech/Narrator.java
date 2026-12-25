package com.mojang.text2speech;

public interface Narrator {
    void say(final String msg, final boolean interrupt);

    // Since Minecraft 26.2
    default void say(final String msg, final boolean interrupt, final float volume) {
        say(msg, interrupt);
    }

    void clear();

    boolean active();

    void destroy();

    static Narrator getNarrator() {
        return new NarratorDummy();
    }

    static void setJNAPath(String sep) {
        System.setProperty("jna.library.path", System.getProperty("jna.library.path") + sep + "./src/natives/resources/");
        System.setProperty("jna.library.path", System.getProperty("jna.library.path") + sep + System.getProperty("java.library.path"));
    }
}
