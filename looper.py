# -*- coding: utf-8 -*-
"""Движок лупера: первый слой, овердуб, undo, метроном, отсчёт, экспорт WAV."""
import threading
import wave
import numpy as np


class Looper:
    MAX_LOOP_S = 120.0     # предохранитель по памяти
    MAX_UNDO = 4

    def __init__(self, sr=44100, block=256):
        self.sr, self.block = int(sr), int(block)
        self.lock = threading.RLock()

        # настройки (пишутся из UI-потока)
        self.mode = 'tempo'        # 'tempo' | 'free'
        self.bpm = 100.0
        self.beats = 8             # длина лупа в долях
        self.count_in = True
        self.click_on = True
        self.monitor = False
        self.in_gain = 1.0
        self.out_gain = 1.0
        self.latency_ms = 0.0
        self.latency_auto = True

        self.in_peak = self.out_peak = 0.0
        self.click = self._make_click()
        self._clear()

    # ---------------- служебное ----------------
    def _clear(self):
        self.loop = None           # np.int16[L]
        self.pos = 0
        self.state = 'empty'       # empty|countin|rec_first|overdub|playing|stopped
        self.layers = 0
        self._chunks = []
        self._rec_frames = 0
        self._undo = []
        self._ci_left = 0
        self._click_cd = 0
        self._click_off = None

    def _make_click(self):
        n = max(1, int(self.sr * 0.03))
        t = np.arange(n, dtype=np.float32) / self.sr
        return (18000.0 * np.exp(-t * 70.0) *
                np.sin(2 * np.pi * 1200.0 * t)).astype(np.float32)

    def set_format(self, sr, block, latency_frames=0):
        with self.lock:
            self.sr, self.block = int(sr), int(block)
            self.click = self._make_click()
            if self.latency_auto:
                self.latency_ms = round(1000.0 * latency_frames / max(1, sr), 1)

    @property
    def beat_frames(self):
        return max(1, int(round(60.0 / max(20.0, self.bpm) * self.sr)))

    def target_frames(self):
        return max(self.block,
                   int(round(self.beats * self.beat_frames / self.block)) * self.block)

    @property
    def loop_frames(self):
        return 0 if self.loop is None else int(self.loop.size)

    @property
    def loop_seconds(self):
        return self.loop_frames / float(self.sr)

    @property
    def progress(self):
        n = self.loop_frames
        return self.pos / n if n else 0.0

    def _snapshot(self):
        if self.loop is not None:
            self._undo.append(self.loop.copy())
            del self._undo[:-self.MAX_UNDO]

    def _click_reset(self):
        self._click_cd, self._click_off = 0, None

    def _add_click(self, out, period):
        """Вписываем щелчки метронома в блок out (float32)."""
        n, i = out.size, 0
        while i < n:
            if self._click_off is not None:
                take = min(n - i, self.click.size - self._click_off)
                out[i:i + take] += self.click[self._click_off:self._click_off + take]
                self._click_off += take
                if self._click_off >= self.click.size:
                    self._click_off = None
                i += take
            else:
                wait = min(n - i, self._click_cd)
                self._click_cd -= wait
                i += wait
                if self._click_cd <= 0:
                    self._click_cd = max(1, period)
                    self._click_off = 0

    def _finish_first(self):
        if not self._chunks:
            self.state = 'empty'
            return
        data = np.concatenate(self._chunks)
        self._chunks, self._rec_frames = [], 0
        if data.size < int(0.2 * self.sr):      # слишком коротко — отмена
            self._clear()
            return
        self.loop = data
        self.pos, self.layers, self.state = 0, 1, 'playing'
        self._undo = []

    # ---------------- команды из UI ----------------
    def rec(self):
        with self.lock:
            st = self.state
            if st == 'empty':
                if self.mode == 'tempo':
                    self.loop = np.zeros(self.target_frames(), dtype=np.int16)
                    self.pos, self.layers, self._undo = 0, 0, []
                    self._click_reset()
                    if self.count_in:
                        self._ci_left = 4 * self.beat_frames
                        self.state = 'countin'
                    else:
                        self.state = 'overdub'
                else:
                    self._chunks, self._rec_frames = [], 0
                    self.state = 'rec_first'
            elif st == 'countin':
                self.pos, self.state = 0, 'overdub'
                self._click_reset()
            elif st == 'rec_first':
                self._finish_first()
            elif st == 'overdub':
                self.layers += 1
                self.state = 'playing'
            elif st in ('playing', 'stopped'):
                self._snapshot()
                if st == 'stopped':
                    self.pos = 0
                self.state = 'overdub'

    def play_stop(self):
        with self.lock:
            st = self.state
            if st in ('playing', 'overdub'):
                if st == 'overdub':
                    self.layers += 1
                self.state, self.pos = 'stopped', 0
            elif st == 'stopped':
                self.state = 'playing'
            elif st == 'rec_first':
                self._finish_first()
            elif st == 'countin':
                self._clear()

    def undo(self):
        with self.lock:
            if self._undo:
                self.loop = self._undo.pop()
                self.layers = max(0, self.layers - 1)
                if self.state == 'overdub':
                    self.state = 'playing'
            elif self.layers <= 1:
                self._clear()

    def clear(self):
        with self.lock:
            self._clear()

    def export_wav(self, path):
        with self.lock:
            if self.loop is None:
                return False
            data, sr = self.loop.tobytes(), self.sr
        with wave.open(path, 'wb') as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(sr)
            w.writeframes(data)
        return True

    # ---------------- аудио-поток ----------------
    def process(self, inp):
        with self.lock:
            n = inp.size
            self.in_peak = float(np.max(np.abs(inp.astype(np.int32)))) / 32768.0
            x = inp.astype(np.float32) * self.in_gain
            out = np.zeros(n, dtype=np.float32)
            st = self.state

            if st == 'countin':
                if self.click_on:
                    self._add_click(out, self.beat_frames)
                if self.monitor:
                    out += x
                self._ci_left -= n
                if self._ci_left <= 0:
                    self.pos, self.state, st = 0, 'overdub', 'overdub'
                    self._click_reset()

            elif st == 'rec_first':
                self._chunks.append(inp.copy())
                self._rec_frames += n
                if self.monitor:
                    out += x
                if self._rec_frames >= int(self.MAX_LOOP_S * self.sr):
                    self._finish_first()

            elif st in ('playing', 'overdub') and self.loop is not None:
                L = self.loop.size
                if self.pos == 0:
                    self._click_reset()
                    if st == 'overdub' and self.layers == 0:
                        self.layers, self.state, st = 1, 'playing', 'playing'

                idx = (self.pos + np.arange(n)) % L
                seg = self.loop[idx].astype(np.float32)

                if st == 'overdub':
                    #补偿:听到的 звучало раньше на величину круговой задержки
                    comp = int(self.latency_ms * self.sr / 1000.0)
                    widx = (idx - comp) % L
                    mixed = np.clip(self.loop[widx].astype(np.float32) + x,
                                    -32768, 32767)
                    self.loop[widx] = mixed.astype(np.int16)
                    out += seg + x
                else:
                    out += seg

                self.pos = (self.pos + n) % L
                if self.click_on and self.mode == 'tempo':
                    self._add_click(out, self.beat_frames)

            else:  # empty / stopped
                if self.monitor:
                    out += x

            out *= self.out_gain
            self.out_peak = float(np.max(np.abs(out))) / 32768.0 if n else 0.0
            return np.clip(out, -32768, 32767).astype(np.int16)