[app]
title = Guitar Looper
package.name = guitarlooper
package.domain = org.example
source.dir = .
source.include_exts = py,png,jpg,kv,atlas
version = 0.1

requirements = python3,kivy==2.3.0,numpy,pyjnius,android

orientation = portrait
fullscreen = 0

android.permissions = android.permission.RECORD_AUDIO, android.permission.MODIFY_AUDIO_SETTINGS
android.api = 34
android.minapi = 24
android.ndk_api = 24
android.archs = arm64-v8a, armeabi-v7a
android.accept_sdk_license = True
android.allow_backup = True
# если numpy не собирается на стабильной ветке:
# p4a.branch = develop

[buildozer]
log_level = 2
warn_on_root = 1