// Microphone for javax.sound.sampled, see JavaApp/src/launcher/com/apple/ios/audio.
//
// Mods open the microphone from threads of their own, at any time, and whether that works depends on
// things only iOS knows: the launcher setting (audio session category), the permission of the app and
// the current audio route. None of that may take the app down. Everything that can fail ends in a
// return value here, and the Java side turns it into a LineUnavailableException.

#import <AVFoundation/AVFoundation.h>
#import <UIKit/UIKit.h>
#include <stdatomic.h>
#include <stdio.h>

#include "jni.h"

// The launcher only writes stdout to latestlog.txt. For apps, NSLog goes to the system log alone.
#define NSLog(...) printf("%s\n", [NSString stringWithFormat:__VA_ARGS__].UTF8String)

// SurfaceViewController listens to this one to tell the player why a mod got no microphone.
// userInfo[@"reason"] is @"disabled" (launcher setting) or @"denied" (iOS permission).
static NSNotificationName const kMicrophoneUnavailable = @"AmethystMicrophoneUnavailable";

// How much audio is kept for a reader that does not keep up. Beyond that the oldest audio goes, so
// that a voice chat continues with what is being said now.
static const NSUInteger kBufferedSeconds = 2;
static const NSTimeInterval kPermissionTimeout = 120;
static const NSTimeInterval kRetryDelay = 1;

#pragma mark Hand-over from the audio thread

// Written on the realtime thread of the audio hardware, read on the conversion queue. One writer, one
// reader and no locks, because the realtime thread must never wait.
#define RAW_CAPACITY (1 << 16)

@interface RawAudio : NSObject {
@public
    float _samples[RAW_CAPACITY];
    _Atomic size_t _written, _read;
}
@end
@implementation RawAudio
@end

static void rawWrite(RawAudio *raw, const float *samples, size_t frames, size_t stride) {
    size_t written = atomic_load_explicit(&raw->_written, memory_order_relaxed);
    size_t space = RAW_CAPACITY - (written - atomic_load_explicit(&raw->_read, memory_order_acquire));
    if (frames > space) frames = space;
    for (size_t i = 0; i < frames; i++) {
        raw->_samples[(written + i) % RAW_CAPACITY] = samples[i * stride];
    }
    atomic_store_explicit(&raw->_written, written + frames, memory_order_release);
}

static size_t rawRead(RawAudio *raw, float *samples, size_t maxFrames) {
    size_t read = atomic_load_explicit(&raw->_read, memory_order_relaxed);
    size_t frames = atomic_load_explicit(&raw->_written, memory_order_acquire) - read;
    if (frames > maxFrames) frames = maxFrames;
    for (size_t i = 0; i < frames; i++) {
        samples[i] = raw->_samples[(read + i) % RAW_CAPACITY];
    }
    atomic_store_explicit(&raw->_read, read + frames, memory_order_release);
    return frames;
}

#pragma mark - Capture

@interface AudioCapture : NSObject
- (instancetype)initWithSampleRate:(double)sampleRate bigEndian:(BOOL)bigEndian;
- (BOOL)start;
- (void)stop;
- (void)flush;
- (void)invalidate;
- (NSUInteger)available;
- (NSUInteger)read:(uint8_t *)data length:(NSUInteger)length;
@end

@implementation AudioCapture {
    AVAudioFormat *_outputFormat;
    BOOL _bigEndian;
    dispatch_queue_t _conversionQueue;

    // Only used on _engineQueue
    dispatch_queue_t _engineQueue;
    AVAudioEngine *_engine;
    RawAudio *_raw;
    dispatch_source_t _rawAvailable;
    NSDate *_lastFailure;
    BOOL _wantsRunning, _retryScheduled, _useTap;

    // Protected by _condition
    NSCondition *_condition;
    NSMutableData *_ring;
    NSUInteger _readPosition, _bufferedBytes;
    BOOL _running, _invalidated;
}

- (instancetype)initWithSampleRate:(double)sampleRate bigEndian:(BOOL)bigEndian {
    self = [super init];
    if (!self) return nil;

    _engineQueue = dispatch_queue_create("org.angelauramc.amethyst.microphone", DISPATCH_QUEUE_SERIAL);
    _conversionQueue = dispatch_queue_create("org.angelauramc.amethyst.microphone.conversion",
        dispatch_queue_attr_make_with_qos_class(DISPATCH_QUEUE_SERIAL, QOS_CLASS_USER_INTERACTIVE, 0));
    _condition = [NSCondition new];
    _bigEndian = bigEndian;
    _outputFormat = [[AVAudioFormat alloc] initWithCommonFormat:AVAudioPCMFormatInt16
        sampleRate:sampleRate channels:1 interleaved:YES];
    _ring = [NSMutableData dataWithLength:(NSUInteger)sampleRate * sizeof(int16_t) * kBufferedSeconds];
    if (!_outputFormat || _ring.length == 0) return nil;

    // Set everything up once without starting, so that open() already fails if it cannot work
    __block BOOL ready;
    dispatch_sync(_engineQueue, ^{
        ready = [self setUpEngine];
    });
    if (!ready) return nil;

    NSNotificationCenter *center = NSNotificationCenter.defaultCenter;
    // Connecting or removing a headset stops the engine and can change the input format
    [center addObserver:self selector:@selector(engineConfigurationChanged:)
        name:AVAudioEngineConfigurationChangeNotification object:nil];
    [center addObserver:self selector:@selector(sessionInterrupted:)
        name:AVAudioSessionInterruptionNotification object:nil];
    [center addObserver:self selector:@selector(mediaServicesReset:)
        name:AVAudioSessionMediaServicesWereResetNotification object:nil];
    // iOS does not promise to tell when an interruption has ended
    [center addObserver:self selector:@selector(appActivated:)
        name:UIApplicationDidBecomeActiveNotification object:nil];
    return self;
}

- (void)dealloc {
    [NSNotificationCenter.defaultCenter removeObserver:self];
    if (_rawAvailable) dispatch_source_cancel(_rawAvailable);
}

#pragma mark Engine (on _engineQueue)

- (void)tearDownEngine {
    AVAudioEngine *engine = _engine;
    _engine = nil;
    @try {
        if (_useTap) [engine.inputNode removeTapOnBus:0];
        [engine stop];
    } @catch (NSException *exception) {
        NSLog(@"[AudioCapture] Could not stop cleanly: %@", exception.reason);
    }
    if (_rawAvailable) dispatch_source_cancel(_rawAvailable);
    _rawAvailable = nil;
    _raw = nil;
}

- (BOOL)setUpEngine {
    [self tearDownEngine];
    @try {
        return [self connectEngine];
    } @catch (NSException *exception) {
        // AVAudioEngine reports problems with the route or the format this way
        NSLog(@"[AudioCapture] Could not set up the microphone: %@", exception.reason);
    }
    [self tearDownEngine];
    if (_useTap) return NO;
    _useTap = YES;
    return [self setUpEngine];
}

- (BOOL)connectEngine {
    // A new engine every time: an existing one keeps reporting the format of the old route
    AVAudioEngine *engine = [AVAudioEngine new];
    AVAudioInputNode *input = engine.inputNode;
    AVAudioFormat *inputFormat = [input outputFormatForBus:0];
    if (inputFormat.sampleRate <= 0 || inputFormat.channelCount == 0 ||
      inputFormat.commonFormat != AVAudioPCMFormatFloat32) {
        NSLog(@"[AudioCapture] The input has no usable format: %@", inputFormat);
        return NO;
    }

    // Microphone arrays have several channels. Only the first one is taken, which is enough for speech.
    AVAudioFormat *rawFormat = [[AVAudioFormat alloc] initStandardFormatWithSampleRate:inputFormat.sampleRate channels:1];
    AVAudioConverter *converter = [[AVAudioConverter alloc] initFromFormat:rawFormat toFormat:_outputFormat];
    if (!converter) {
        NSLog(@"[AudioCapture] Cannot convert from %@ to %@", rawFormat, _outputFormat);
        return NO;
    }

    RawAudio *raw = [RawAudio new];
    __weak AudioCapture *weakSelf = self;
    dispatch_source_t rawAvailable = dispatch_source_create(DISPATCH_SOURCE_TYPE_DATA_ADD, 0, 0, _conversionQueue);
    dispatch_source_set_event_handler(rawAvailable, ^{
        [weakSelf convert:raw with:converter];
    });
    dispatch_activate(rawAvailable);
    _rawAvailable = rawAvailable;
    _raw = raw;

    size_t stride = inputFormat.isInterleaved ? inputFormat.channelCount : 1;
    if (_useTap) {
        [input installTapOnBus:0 bufferSize:(AVAudioFrameCount)(inputFormat.sampleRate / 10) format:inputFormat
        block:^(AVAudioPCMBuffer *buffer, AVAudioTime *when) {
            if (!buffer.floatChannelData) return;
            rawWrite(raw, buffer.floatChannelData[0], buffer.frameLength, buffer.stride);
            dispatch_source_merge_data(rawAvailable, 1);
        }];
    } else {
        // A tap delivers 100 ms at a time, which makes speech arrive in bursts. A sink gets every
        // buffer of the hardware, usually 5 to 20 ms.
        AVAudioSinkNode *sink = [[AVAudioSinkNode alloc] initWithReceiverBlock:
        ^OSStatus(const AudioTimeStamp *timestamp, AVAudioFrameCount frameCount, const AudioBufferList *inputData) {
            if (inputData->mNumberBuffers > 0 && inputData->mBuffers[0].mData) {
                rawWrite(raw, inputData->mBuffers[0].mData, frameCount, stride);
                dispatch_source_merge_data(rawAvailable, 1);
            }
            return noErr;
        }];
        [engine attachNode:sink];
        [engine connect:input to:sink format:inputFormat];
    }
    [engine prepare];
    _engine = engine;
    NSLog(@"[AudioCapture] Ready (%@), converting from %@ to %@", _useTap ? @"tap" : @"sink", inputFormat, _outputFormat);
    return YES;
}

- (BOOL)startEngine {
    // Voice chats call start() again and again until it works
    if (_lastFailure && -_lastFailure.timeIntervalSinceNow < kRetryDelay) return NO;

    NSError *error;
    BOOL started = NO;
    if (_engine || [self setUpEngine]) {
        @try {
            started = [_engine startAndReturnError:&error];
        } @catch (NSException *exception) {
            NSLog(@"[AudioCapture] Exception while starting: %@", exception.reason);
        }
    }
    if (!started) {
        NSLog(@"[AudioCapture] Could not start the microphone: %@", error);
        [self tearDownEngine];
    } else if (!_useTap) {
        [self checkSinkOf:_engine];
    }
    _lastFailure = started ? nil : NSDate.date;
    return started;
}

// If nothing arrives through the sink even though the engine runs, go on with a tap
- (void)checkSinkOf:(AVAudioEngine *)engine {
    __weak AudioCapture *weakSelf = self;
    dispatch_after(dispatch_time(DISPATCH_TIME_NOW, 2 * NSEC_PER_SEC), _engineQueue, ^{
        AudioCapture *capture = weakSelf;
        if (!capture || capture->_engine != engine || !engine.isRunning) return;
        if (atomic_load(&capture->_raw->_written) > 0) return;
        NSLog(@"[AudioCapture] No audio from the sink, switching to a tap");
        [capture tearDownEngine];
        capture->_useTap = YES;
        [capture restartEngine];
    });
}

// Java keeps considering the line running, so this has to try until it works or stop() is called
- (void)restartEngine {
    [self tearDownEngine];
    if (!_wantsRunning) return;
    _lastFailure = nil;
    if ([self startEngine] || _retryScheduled) return;

    _retryScheduled = YES;
    __weak AudioCapture *weakSelf = self;
    dispatch_after(dispatch_time(DISPATCH_TIME_NOW, 2 * NSEC_PER_SEC), _engineQueue, ^{
        AudioCapture *capture = weakSelf;
        if (!capture) return;
        capture->_retryScheduled = NO;
        if (!capture->_engine) [capture restartEngine];
    });
}

- (void)engineConfigurationChanged:(NSNotification *)notification {
    id engine = notification.object;
    dispatch_async(_engineQueue, ^{
        // The engine stops itself if the change affects it
        if (engine != self->_engine || self->_engine.isRunning) return;
        NSLog(@"[AudioCapture] The audio route has changed");
        [self restartEngine];
    });
}

- (void)sessionInterrupted:(NSNotification *)notification {
    NSUInteger type = [notification.userInfo[AVAudioSessionInterruptionTypeKey] unsignedIntegerValue];
    if (type != AVAudioSessionInterruptionTypeEnded) return;
    dispatch_async(_engineQueue, ^{
        if (!self->_wantsRunning) return;
        [AVAudioSession.sharedInstance setActive:YES error:nil];
        [self restartEngine];
    });
}

- (void)appActivated:(NSNotification *)notification {
    dispatch_async(_engineQueue, ^{
        if (!self->_wantsRunning || self->_engine.isRunning) return;
        [AVAudioSession.sharedInstance setActive:YES error:nil];
        [self restartEngine];
    });
}

- (void)mediaServicesReset:(NSNotification *)notification {
    dispatch_async(_engineQueue, ^{
        [self restartEngine];
    });
}

#pragma mark Audio data

// On _conversionQueue
- (void)convert:(RawAudio *)raw with:(AVAudioConverter *)converter {
    AVAudioPCMBuffer *input = [[AVAudioPCMBuffer alloc] initWithPCMFormat:converter.inputFormat frameCapacity:RAW_CAPACITY / 4];
    if (!input) return;
    double ratio = _outputFormat.sampleRate / converter.inputFormat.sampleRate;

    size_t frames;
    while ((frames = rawRead(raw, input.floatChannelData[0], input.frameCapacity)) > 0) {
        input.frameLength = (AVAudioFrameCount)frames;
        AVAudioPCMBuffer *output = [[AVAudioPCMBuffer alloc] initWithPCMFormat:_outputFormat
            frameCapacity:(AVAudioFrameCount)ceil(frames * ratio) + 64];
        if (!output) return;

        __block BOOL consumed = NO;
        NSError *error;
        AVAudioConverterOutputStatus status = [converter convertToBuffer:output error:&error
        withInputFromBlock:^AVAudioBuffer *(AVAudioPacketCount count, AVAudioConverterInputStatus *inputStatus) {
            if (consumed) {
                *inputStatus = AVAudioConverterInputStatus_NoDataNow;
                return nil;
            }
            consumed = YES;
            *inputStatus = AVAudioConverterInputStatus_HaveData;
            return input;
        }];
        if (status == AVAudioConverterOutputStatus_Error || output.frameLength == 0) continue;

        int16_t *samples = output.int16ChannelData[0];
        if (_bigEndian) {
            for (AVAudioFrameCount i = 0; i < output.frameLength; i++) {
                samples[i] = (int16_t)OSSwapInt16((uint16_t)samples[i]);
            }
        }
        [self store:(const uint8_t *)samples length:output.frameLength * sizeof(int16_t)];
    }
}

- (void)store:(const uint8_t *)data length:(NSUInteger)length {
    [_condition lock];
    NSUInteger size = _ring.length;
    if (_running && length <= size) {
        uint8_t *ring = _ring.mutableBytes;
        if (_bufferedBytes + length > size) {
            NSUInteger dropped = _bufferedBytes + length - size;
            _readPosition = (_readPosition + dropped) % size;
            _bufferedBytes -= dropped;
        }
        NSUInteger writePosition = (_readPosition + _bufferedBytes) % size;
        NSUInteger first = MIN(length, size - writePosition);
        memcpy(ring + writePosition, data, first);
        memcpy(ring, data + first, length - first);
        _bufferedBytes += length;
        [_condition broadcast];
    }
    [_condition unlock];
}

- (NSUInteger)available {
    [_condition lock];
    NSUInteger bytes = _bufferedBytes;
    [_condition unlock];
    return bytes;
}

// Waits until all of length is there, or returns less once the line is stopped, the way
// TargetDataLine.read() is documented
- (NSUInteger)read:(uint8_t *)data length:(NSUInteger)length {
    NSUInteger done = 0;
    [_condition lock];
    while (done < length) {
        while (_bufferedBytes == 0 && _running && !_invalidated) {
            [_condition wait];
        }
        if (_bufferedBytes == 0 || _invalidated) break;

        NSUInteger size = _ring.length;
        NSUInteger chunk = MIN(MIN(length - done, _bufferedBytes), size - _readPosition);
        memcpy(data + done, (const uint8_t *)_ring.bytes + _readPosition, chunk);
        _readPosition = (_readPosition + chunk) % size;
        _bufferedBytes -= chunk;
        done += chunk;
    }
    [_condition unlock];
    return done;
}

- (void)setRunning:(BOOL)running {
    [_condition lock];
    _running = running && !_invalidated;
    [_condition broadcast];
    [_condition unlock];
}

#pragma mark Control

- (BOOL)start {
    __block BOOL started;
    dispatch_sync(_engineQueue, ^{
        started = [self startEngine];
        self->_wantsRunning = started;
        [self setRunning:started];
    });
    return started;
}

- (void)stop {
    // First let go of a waiting reader, then of the hardware
    [self setRunning:NO];
    dispatch_sync(_engineQueue, ^{
        self->_wantsRunning = NO;
        [self tearDownEngine];
    });
}

- (void)flush {
    [_condition lock];
    _readPosition = _bufferedBytes = 0;
    [_condition unlock];
}

- (void)invalidate {
    [NSNotificationCenter.defaultCenter removeObserver:self];
    [_condition lock];
    _invalidated = YES;
    _running = NO;
    [_condition broadcast];
    [_condition unlock];
    dispatch_sync(_engineQueue, ^{
        self->_wantsRunning = NO;
        [self tearDownEngine];
    });
}

@end

#pragma mark - Permission

// Why the microphone cannot be used right now, or nil. An unanswered permission request is no reason,
// opening the microphone is what brings it up.
static NSString *unavailableReason(AVAudioSession *session) {
    if (![session.category isEqualToString:AVAudioSessionCategoryPlayAndRecord] &&
      ![session.category isEqualToString:AVAudioSessionCategoryRecord]) {
        return @"disabled";
    }
    if (session.recordPermission == AVAudioSessionRecordPermissionDenied) {
        return @"denied";
    }
    return session.inputAvailable ? nil : @"no input";
}

static BOOL checkAvailable(AVAudioSession *session) {
    NSString *reason = unavailableReason(session);
    if (!reason) return YES;

    static atomic_flag reported = ATOMIC_FLAG_INIT;
    if (!atomic_flag_test_and_set(&reported)) {
        NSLog(@"[AudioCapture] A mod asked for the microphone, but it is not available: %@", reason);
        dispatch_async(dispatch_get_main_queue(), ^{
            [NSNotificationCenter.defaultCenter postNotificationName:kMicrophoneUnavailable
                object:nil userInfo:@{@"reason": reason}];
        });
    }
    return NO;
}

static BOOL hasRecordPermission(AVAudioSession *session) {
    if (session.recordPermission == AVAudioSessionRecordPermissionUndetermined) {
        if (NSThread.isMainThread) return NO;
        // First use. The input has no format until the player has answered, so wait for that.
        NSLog(@"[AudioCapture] Waiting for the microphone permission");
        dispatch_semaphore_t answered = dispatch_semaphore_create(0);
        [session requestRecordPermission:^(BOOL granted) {
            dispatch_semaphore_signal(answered);
        }];
        dispatch_semaphore_wait(answered, dispatch_time(DISPATCH_TIME_NOW, (int64_t)(kPermissionTimeout * NSEC_PER_SEC)));
    }
    return session.recordPermission == AVAudioSessionRecordPermissionGranted;
}

static AudioCapture *openCapture(double sampleRate, BOOL bigEndian) {
    AVAudioSession *session = AVAudioSession.sharedInstance;
    if (!checkAvailable(session)) return nil;
    if (!hasRecordPermission(session)) {
        NSLog(@"[AudioCapture] iOS does not allow this app to use the microphone");
        return nil;
    }
    return [[AudioCapture alloc] initWithSampleRate:sampleRate bigEndian:bigEndian];
}

#pragma mark - JNI

// Java only ever sees a number. close() may run while another thread is still inside read(), and with
// the table that thread keeps its capture alive until it is done.
static NSMutableDictionary<NSNumber *, AudioCapture *> *captures;
static jlong lastHandle;

static AudioCapture *captureForHandle(jlong handle) {
    @synchronized (AudioCapture.class) {
        return captures[@(handle)];
    }
}

// Called whenever a mod looks for microphones
JNIEXPORT jboolean JNICALL Java_com_apple_ios_audio_NativeAudioCapture_isAvailable(JNIEnv *env, jclass clazz) {
    @autoreleasepool {
        return checkAvailable(AVAudioSession.sharedInstance) ? JNI_TRUE : JNI_FALSE;
    }
}

JNIEXPORT jlong JNICALL Java_com_apple_ios_audio_NativeAudioCapture_init(
    JNIEnv *env, jclass clazz, jfloat sampleRate, jboolean bigEndian) {
    @autoreleasepool {
        AudioCapture *capture;
        @try {
            capture = openCapture(sampleRate, bigEndian);
        } @catch (NSException *exception) {
            NSLog(@"[AudioCapture] Could not open the microphone: %@", exception.reason);
        }
        if (!capture) return 0;

        @synchronized (AudioCapture.class) {
            if (!captures) captures = [NSMutableDictionary new];
            captures[@(++lastHandle)] = capture;
            return lastHandle;
        }
    }
}

JNIEXPORT jboolean JNICALL Java_com_apple_ios_audio_NativeAudioCapture_start(
    JNIEnv *env, jclass clazz, jlong handle) {
    @autoreleasepool {
        return [captureForHandle(handle) start] ? JNI_TRUE : JNI_FALSE;
    }
}

JNIEXPORT void JNICALL Java_com_apple_ios_audio_NativeAudioCapture_stop(
    JNIEnv *env, jclass clazz, jlong handle) {
    @autoreleasepool {
        [captureForHandle(handle) stop];
    }
}

JNIEXPORT void JNICALL Java_com_apple_ios_audio_NativeAudioCapture_flush(
    JNIEnv *env, jclass clazz, jlong handle) {
    @autoreleasepool {
        [captureForHandle(handle) flush];
    }
}

JNIEXPORT void JNICALL Java_com_apple_ios_audio_NativeAudioCapture_release(
    JNIEnv *env, jclass clazz, jlong handle) {
    @autoreleasepool {
        AudioCapture *capture;
        @synchronized (AudioCapture.class) {
            capture = captures[@(handle)];
            [captures removeObjectForKey:@(handle)];
        }
        [capture invalidate];
    }
}

JNIEXPORT jint JNICALL Java_com_apple_ios_audio_NativeAudioCapture_available(
    JNIEnv *env, jclass clazz, jlong handle) {
    @autoreleasepool {
        return (jint)[captureForHandle(handle) available];
    }
}

JNIEXPORT jint JNICALL Java_com_apple_ios_audio_NativeAudioCapture_read(
    JNIEnv *env, jclass clazz, jlong handle, jbyteArray buffer, jint offset, jint length) {
    @autoreleasepool {
        AudioCapture *capture = captureForHandle(handle);
        if (!capture || length <= 0) return 0;

        NSMutableData *data = [NSMutableData dataWithLength:(NSUInteger)length];
        jint count = (jint)[capture read:data.mutableBytes length:data.length];
        // Checks the bounds and raises the matching Java exception
        (*env)->SetByteArrayRegion(env, buffer, offset, count, data.bytes);
        return count;
    }
}
