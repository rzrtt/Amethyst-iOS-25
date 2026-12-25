"""MobileGlues on an ANGLE that offers as little as the one on an iPad, for run.py and tests/sdl3/run.py"""

import json
import os
import re
import shutil
import subprocess

HERE = os.path.abspath(os.path.dirname(__file__))

# From the log of an iPad Pro with an M2
MOBILEGLUES_CONFIG = {
    'enableANGLE': 0, 'enableNoError': 0, 'enableExtGL43': 1, 'enableExtTimerQuery': 1, 'enableExtComputeShader': 0,
    'enableExtDirectStateAccess': 0, 'maxGlslCacheSize': 32, 'multidrawMode': 0, 'angleDepthClearFixMode': 0,
    'customGLVersion': 46, 'fsr1Setting': 0
}


def compile_library(source, output, *options):
    subprocess.run(['cc', '-shared', '-fPIC', '-Wall', '-Wno-unused-parameter', '-o', output, f'{HERE}/{source}',
                    '-Wl,--no-as-needed', *options, '-ldl', '-lpthread'], check=True)


def prepare(native, angle):
    """Puts gles.c in front of the libEGL.so and libGLESv2.so in the directory angle"""
    for directory in (f'{native}/angle', f'{native}/gles'):
        shutil.rmtree(directory, ignore_errors=True)
    os.makedirs(f'{native}/gles')
    # MobileGlues looks for libEGL.so and has to find gles.c, so the one of ANGLE gets another name
    shutil.copytree(angle, f'{native}/angle')
    with open(f'{native}/angle/libEGL.so', 'rb') as file:
        library = file.read()
    assert library.count(b'\0libEGL.so\0') == 1
    with open(f'{native}/angle/libAGL.so', 'wb') as file:
        file.write(library.replace(b'\0libEGL.so\0', b'\0libAGL.so\0'))
    compile_library('gles.c', f'{native}/gles/libEGL.so', f'-L{native}/angle', '-l:libAGL.so', '-l:libGLESv2.so',
                    f'-Wl,-rpath,{native}/angle')
    os.symlink('libEGL.so', f'{native}/gles/libGLESv3.so')


def environment(native, directory, library):
    """For a game that runs in this directory"""
    os.mkdir(f'{directory}/MG')
    with open(f'{directory}/MG/config.json', 'w') as file:
        json.dump(MOBILEGLUES_CONFIG, file)
    # Without provokingVertex, ANGLE takes flat values from the first corner, like Metal does
    return {'MOBILEGLUES': library, 'EGL_LIBRARY': f'{native}/gles/libEGL.so', 'LD_LIBRARY_PATH': f'{native}/gles',
            'MG_DIR_PATH': f'{directory}/MG', 'ANGLE_FEATURE_OVERRIDES_DISABLED': 'provokingVertex'}


def errors(log_path):
    """Except GL_INVALID_ENUM, the game tries a few things that OpenGL ES does not have"""
    with open(log_path, errors='replace') as log:
        return re.findall(r"^\[ANGLE\] error (?!0x500).*|.*Failed to create shader rendering pipeline.*|.*Couldn't compile .*",
                          log.read(), re.MULTILINE)
