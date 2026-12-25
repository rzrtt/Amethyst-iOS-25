package com.apple.ios.audio;

import java.util.List;
import java.util.concurrent.CopyOnWriteArrayList;
import javax.sound.sampled.*;

public class IOSTargetDataLine implements TargetDataLine {

    private AudioFormat format;
    private int bufferSize;
    private volatile boolean open, running;
    private long nativeHandle;
    private final Object lock = new Object();
    private final List<LineListener> listeners = new CopyOnWriteArrayList<>();

    @Override
    public void open() throws LineUnavailableException {
        throw new LineUnavailableException("Use open(AudioFormat) instead");
    }

    @Override
    public void open(AudioFormat format, int bufferSize) throws LineUnavailableException {
        synchronized (lock) {
            if (open) close();
        }
        if (format.getEncoding() != AudioFormat.Encoding.PCM_SIGNED
                || format.getSampleSizeInBits() != 16
                || format.getChannels() != 1) {
            throw new LineUnavailableException("Unsupported format: " + format);
        }
        if (format.getSampleRate() <= 0) {
            format = new AudioFormat(48000, 16, 1, true, format.isBigEndian());
        }
        long handle;
        try {
            handle = NativeAudioCapture.init(format.getSampleRate(), format.isBigEndian());
        } catch (LinkageError e) {
            throw unavailable("The native part of the microphone support is missing", e);
        }
        if (handle == 0) {
            throw new LineUnavailableException("The microphone is not available. Check \"Allow microphone input\" "
                + "in the launcher settings and the microphone permission in the Settings app.");
        }
        synchronized (lock) {
            this.format = format;
            this.bufferSize = Math.max(bufferSize, 4096);
            nativeHandle = handle;
            open = true;
        }
        fireEvent(LineEvent.Type.OPEN);
    }

    @Override
    public void open(AudioFormat format) throws LineUnavailableException {
        open(format, 4096);
    }

    @Override
    public void close() {
        long handle;
        synchronized (lock) {
            if (!open) return;
            if (running) {
                running = false;
                NativeAudioCapture.stop(nativeHandle);
            }
            open = false;
            handle = nativeHandle;
            nativeHandle = 0;
        }
        if (handle != 0) {
            NativeAudioCapture.release(handle);
        }
        fireEvent(LineEvent.Type.CLOSE);
    }

    @Override
    public boolean isOpen() {
        return open;
    }

    @Override
    public void start() {
        synchronized (lock) {
            if (!open || running) return;
            // Not running if this fails, so that nobody waits in read() for audio that never comes
            running = NativeAudioCapture.start(nativeHandle);
            if (!running) return;
        }
        fireEvent(LineEvent.Type.START);
    }

    @Override
    public void stop() {
        synchronized (lock) {
            if (!running) return;
            running = false;
            NativeAudioCapture.stop(nativeHandle);
        }
        fireEvent(LineEvent.Type.STOP);
    }

    @Override
    public boolean isRunning() {
        return running;
    }

    @Override
    public boolean isActive() {
        return running;
    }

    @Override
    public AudioFormat getFormat() {
        return format;
    }

    @Override
    public int getBufferSize() {
        return bufferSize;
    }

    @Override
    public int available() {
        long handle;
        synchronized (lock) {
            if (!open) return 0;
            handle = nativeHandle;
        }
        return NativeAudioCapture.available(handle);
    }

    @Override
    public int read(byte[] b, int off, int len) {
        long handle;
        synchronized (lock) {
            if (!open) return 0;
            handle = nativeHandle;
        }
        // Not under the lock: this waits until enough audio is there or the line is stopped
        return NativeAudioCapture.read(handle, b, off, len);
    }

    public int remaining() {
        return 0;
    }

    @Override
    public float getLevel() {
        return AudioSystem.NOT_SPECIFIED;
    }

    @Override
    public void drain() {
    }

    @Override
    public void flush() {
        synchronized (lock) {
            if (open) NativeAudioCapture.flush(nativeHandle);
        }
    }

    @Override
    public long getLongFramePosition() {
        return 0;
    }

    @Override
    public int getFramePosition() {
        return 0;
    }

    @Override
    public long getMicrosecondPosition() {
        return 0;
    }

    @Override
    public void addLineListener(LineListener listener) {
        if (!listeners.contains(listener)) listeners.add(listener);
    }

    @Override
    public void removeLineListener(LineListener listener) {
        listeners.remove(listener);
    }

    @Override
    public Control[] getControls() {
        return new Control[0];
    }

    @Override
    public boolean isControlSupported(Control.Type control) {
        return false;
    }

    @Override
    public Control getControl(Control.Type control) {
        throw new IllegalArgumentException("Unsupported control: " + control);
    }

    @Override
    public Line.Info getLineInfo() {
        return new DataLine.Info(TargetDataLine.class, format, bufferSize);
    }

    private static LineUnavailableException unavailable(String message, Throwable cause) {
        LineUnavailableException e = new LineUnavailableException(message);
        e.initCause(cause);
        return e;
    }

    private void fireEvent(LineEvent.Type type) {
        LineEvent event = new LineEvent(this, type, getLongFramePosition());
        for (LineListener l : listeners) {
            l.update(event);
        }
    }
}
