package com.apple.ios.audio;

class NativeAudioCapture {
    static {
        System.loadLibrary("audio_capture");
    }

    /** Whether opening the microphone has a chance, given the launcher setting and the permission. */
    static native boolean isAvailable();
    /** Signed 16-bit mono. Returns 0 if the microphone cannot be used. */
    static native long init(float sampleRate, boolean bigEndian);
    static native boolean start(long handle);
    static native void stop(long handle);
    static native void flush(long handle);
    static native void release(long handle);
    static native int read(long handle, byte[] buffer, int offset, int length);
    static native int available(long handle);
}
