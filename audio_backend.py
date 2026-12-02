# -*- coding: utf-8 -*-
"""
Полнодуплексный звук.
Android: AudioRecord + AudioTrack через pyjnius (ByteBuffer, чтобы не путать
         перегрузки read/write с short[]/byte[]).
ПК:      sounddevice (для отладки).

Единый API: open() / read(n) -> np.int16[n] / write(np.int16[n]) / close()
"""
from array import array
import numpy as np
from kivy.utils import platform


def _to_bytes(a):
    """Java byte[] -> bytes. pyjnius в разных версиях отдаёт list/bytes/bytearray."""
    if isinstance(a, (bytes, bytearray, memoryview)):
        return bytes(a)
    try:
        return array('b', a).tobytes()      # список знаковых байт
    except OverflowError:
        return array('B', a).tobytes()      # список беззнаковых байт


class AndroidBackend:
    name = 'android'

    def __init__(self, sr=44100, block=256):
        self.sr, self.block = sr, block
        self.rec = self.trk = None
        self.latency_frames = 0
        self._wrap_bytes = None             # кэшируем способ передачи byte[]

    def _native_props(self):
        """Нативные SR/размер буфера устройства — минимальная задержка."""
        try:
            from jnius import autoclass, cast
            PA = autoclass('org.kivy.android.PythonActivity')
            Context = autoclass('android.content.Context')
            AM = autoclass('android.media.AudioManager')
            am = cast('android.media.AudioManager',
                      PA.mActivity.getSystemService(Context.AUDIO_SERVICE))
            sr = int(am.getProperty(AM.PROPERTY_OUTPUT_SAMPLE_RATE))
            bl = int(am.getProperty(AM.PROPERTY_OUTPUT_FRAMES_PER_BUFFER))
            if 8000 <= sr <= 192000:
                self.sr = sr
            if 16 <= bl <= 2048:
                self.block = bl
        except Exception as e:
            print('audio props:', e)

    def open(self):
        from jnius import autoclass
        self._native_props()

        AudioRecord = autoclass('android.media.AudioRecord')
        AudioTrack = autoclass('android.media.AudioTrack')
        AudioFormat = autoclass('android.media.AudioFormat')
        AudioSource = autoclass('android.media.MediaRecorder$AudioSource')
        AudioManager = autoclass('android.media.AudioManager')
        self._BB = autoclass('java.nio.ByteBuffer')

        sr, block = self.sr, self.block
        cin, cout = AudioFormat.CHANNEL_IN_MONO, AudioFormat.CHANNEL_OUT_MONO
        pcm16 = AudioFormat.ENCODING_PCM_16BIT

        min_in = AudioRecord.getMinBufferSize(sr, cin, pcm16)
        min_out = AudioTrack.getMinBufferSize(sr, cout, pcm16)
        if min_in <= 0 or min_out <= 0:
            raise RuntimeError('Устройство не поддерживает PCM16 @ %d Гц' % sr)

        in_bytes = max(min_in * 2, block * 2 * 4)
        out_bytes = max(min_out * 2, block * 2 * 6)

        # UNPROCESSED = без AGC/шумодава (важно для гитары), иначе деградируем
        self.rec = None
        for src in (getattr(AudioSource, 'UNPROCESSED', 9),
                    getattr(AudioSource, 'VOICE_RECOGNITION', 6),
                    AudioSource.MIC):
            r = AudioRecord(src, sr, cin, pcm16, in_bytes)
            if r.getState() == AudioRecord.STATE_INITIALIZED:
                self.rec = r
                break
            r.release()
        if self.rec is None:
            raise RuntimeError('Не открылся вход (нет разрешения RECORD_AUDIO?)')

        self.trk = AudioTrack(AudioManager.STREAM_MUSIC, sr, cout, pcm16,
                              out_bytes, AudioTrack.MODE_STREAM)
        if self.trk.getState() != AudioTrack.STATE_INITIALIZED:
            raise RuntimeError('Не открылся AudioTrack')

        self._in_buf = self._BB.allocate(block * 2)
        # грубая оценка круговой задержки, потом калибруется слайдером
        self.latency_frames = (in_bytes // 2 + out_bytes // 2) // 2

        self.rec.startRecording()
        self.trk.play()

    def read(self, n):
        buf = self._in_buf
        buf.clear()
        got = self.rec.read(buf, n * 2)          # 2 аргумента -> read(ByteBuffer,int)
        if got <= 0:
            return np.zeros(n, dtype=np.int16)
        raw = _to_bytes(buf.array())
        a = np.frombuffer(raw, dtype='<i2', count=got // 2).copy()
        if a.size < n:
            a = np.pad(a, (0, n - a.size))
        return a

    def _jbuffer(self, raw):
        if self._wrap_bytes is None:
            try:
                b = self._BB.wrap(raw)          # bytes -> byte[]
                self._wrap_bytes = True
                return b
            except Exception:
                self._wrap_bytes = False
        if self._wrap_bytes:
            return self._BB.wrap(raw)
        return self._BB.wrap(list(array('b', raw)))

    def write(self, y):
        raw = y.astype('<i2', copy=False).tobytes()
        self.trk.write(self._jbuffer(raw), len(raw))   # write(ByteBuffer,int)

    def close(self):
        for obj, stop in ((self.rec, 'stop'), (self.trk, 'stop')):
            if obj is None:
                continue
            try:
                getattr(obj, stop)()
            except Exception:
                pass
            try:
                obj.release()
            except Exception:
                pass
        self.rec = self.trk = None


class DesktopBackend:
    name = 'desktop'

    def __init__(self, sr=44100, block=256):
        self.sr, self.block = sr, block
        self.stream = None
        self.latency_frames = 0

    def open(self):
        import sounddevice as sd
        self.stream = sd.Stream(samplerate=self.sr, channels=1, dtype='int16',
                                blocksize=self.block, latency='low')
        self.stream.start()
        self.latency_frames = int(sum(self.stream.latency) * self.sr)

    def read(self, n):
        data, _ = self.stream.read(n)
        return data[:, 0].copy()

    def write(self, y):
        self.stream.write(y.reshape(-1, 1))

    def close(self):
        if self.stream:
            try:
                self.stream.stop()
                self.stream.close()
            finally:
                self.stream = None


def make_backend(sr=44100, block=256):
    if platform == 'android':
        return AndroidBackend(sr, block)
    return DesktopBackend(sr, block)