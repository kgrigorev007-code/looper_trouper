# -*- coding: utf-8 -*-
import os
import threading
import time
import traceback
from datetime import datetime

from kivy.app import App
from kivy.clock import Clock
from kivy.lang import Builder
from kivy.utils import platform

from looper import Looper
from audio_backend import make_backend

KV = '''
#:import dp kivy.metrics.dp

BoxLayout:
    orientation: 'vertical'
    padding: dp(10)
    spacing: dp(6)
    canvas.before:
        Color:
            rgba: 0.06, 0.06, 0.08, 1
        Rectangle:
            pos: self.pos
            size: self.size

    Label:
        text: 'GUITAR LOOPER'
        bold: True
        font_size: '18sp'
        size_hint_y: None
        height: dp(24)

    Label:
        id: status
        text: 'инициализация...'
        font_size: '13sp'
        size_hint_y: None
        height: dp(34)
        color: 0.85, 0.9, 1, 1

    ProgressBar:
        id: level
        max: 1
        value: 0
        size_hint_y: None
        height: dp(8)

    ProgressBar:
        id: loopbar
        max: 1
        value: 0
        size_hint_y: None
        height: dp(14)

    GridLayout:
        cols: 2
        spacing: dp(6)
        size_hint_y: None
        height: dp(92)
        Button:
            id: btn_rec
            text: 'REC'
            font_size: '22sp'
            background_normal: ''
            background_color: 0.6, 0.15, 0.15, 1
            on_press: app.press_rec()
        Button:
            id: btn_play
            text: 'PLAY'
            font_size: '20sp'
            background_normal: ''
            background_color: 0.18, 0.42, 0.24, 1
            on_press: app.press_play()

    GridLayout:
        cols: 2
        spacing: dp(6)
        size_hint_y: None
        height: dp(46)
        Button:
            text: 'UNDO слой'
            on_press: app.press_undo()
        Button:
            text: 'CLEAR'
            on_press: app.press_clear()

    ScrollView:
        do_scroll_x: False
        GridLayout:
            cols: 2
            size_hint_y: None
            height: self.minimum_height
            row_default_height: dp(42)
            row_force_default: True
            spacing: dp(4)

            Label:
                text: 'Режим'
            Spinner:
                id: mode
                text: 'По темпу'
                values: ['По темпу', 'Свободно']
                on_text: app.set_mode(self.text)

            Label:
                text: 'Долей в лупе'
            Spinner:
                id: beats
                text: '8'
                values: ['4', '8', '12', '16', '32']
                on_text: app.set_beats(self.text)

            Label:
                text: 'Темп: %d BPM' % int(bpm.value)
            Slider:
                id: bpm
                min: 40
                max: 220
                step: 1
                value: 100
                on_value: app.set_bpm(self.value)

            Label:
                text: 'Метроном'
            ToggleButton:
                id: click
                state: 'down'
                text: 'вкл' if self.state == 'down' else 'выкл'
                on_state: app.set_click(self.state == 'down')

            Label:
                text: 'Отсчёт (1 такт)'
            ToggleButton:
                id: countin
                state: 'down'
                text: 'вкл' if self.state == 'down' else 'выкл'
                on_state: app.set_countin(self.state == 'down')

            Label:
                text: 'Мониторинг (наушники!)'
                font_size: '12sp'
            ToggleButton:
                id: monitor
                text: 'вкл' if self.state == 'down' else 'выкл'
                on_state: app.set_monitor(self.state == 'down')

            Label:
                text: 'Вход: %.2f' % gin.value
            Slider:
                id: gin
                min: 0
                max: 3
                step: 0.05
                value: 1
                on_value: app.set_in_gain(self.value)

            Label:
                text: 'Выход: %.2f' % gout.value
            Slider:
                id: gout
                min: 0
                max: 1.5
                step: 0.05
                value: 1
                on_value: app.set_out_gain(self.value)

            Label:
                text: 'Компенсация: %d мс' % int(lat.value)
                font_size: '12sp'
            Slider:
                id: lat
                min: 0
                max: 200
                step: 1
                value: 0
                on_value: app.set_latency(self.value)

            Button:
                text: 'SAVE WAV'
                on_press: app.press_save()
            Label:
                text: 'файл в папке приложения'
                font_size: '11sp'
'''

STATE_RU = {
    'empty': 'пусто — жми REC',
    'countin': 'отсчёт…',
    'rec_first': 'запись первого слоя…',
    'overdub': 'ОВЕРДЖБ',
    'playing': 'играет',
    'stopped': 'стоп',
}
REC_RU = {
    'empty': 'REC',
    'countin': 'СТАРТ',
    'rec_first': 'ГОТОВО',
    'overdub': 'КОНЕЦ СЛОЯ',
    'playing': 'OVERDUB',
    'stopped': 'OVERDUB',
}


class AudioWorker(threading.Thread):
    """Чтение -> обработка -> запись. Тактируется блокирующим read()."""

    def __init__(self, backend, looper):
        super().__init__(daemon=True)
        self.backend, self.looper = backend, looper
        self.stop_event = threading.Event()
        self.ready = False
        self.error = None

    def run(self):
        try:
            if platform == 'android':
                try:
                    from jnius import autoclass
                    autoclass('android.os.Process').setThreadPriority(-16)  # AUDIO
                except Exception:
                    pass
            self.backend.open()
            self.looper.set_format(self.backend.sr, self.backend.block,
                                   self.backend.latency_frames)
            self.ready = True
            n = self.backend.block
            while not self.stop_event.is_set():
                x = self.backend.read(n)
                y = self.looper.process(x)
                self.backend.write(y)
        except Exception:
            self.error = traceback.format_exc()
            print(self.error)
        finally:
            try:
                self.backend.close()
            except Exception:
                pass
            self.ready = False


class LooperApp(App):
    def build(self):
        self.title = 'Guitar Looper'
        self.root = Builder.load_string(KV)
        self.looper = None
        self.backend = None
        self.worker = None
        self.pending = {}
        self._perm = (platform != 'android')
        self._flash = None
        self._lat_shown = False
        Clock.schedule_interval(self.update_ui, 1 / 20.)
        return self.root

    # ---------- жизненный цикл ----------
    def on_start(self):
        if platform == 'android':
            self._keep_screen_on()
            from android.permissions import request_permissions, Permission
            request_permissions([Permission.RECORD_AUDIO], self._on_perm)

    def _on_perm(self, permissions, grants):
        self._perm = bool(grants) and all(grants)

    def _keep_screen_on(self):
        try:
            from jnius import autoclass
            from android.runnable import run_on_ui_thread

            @run_on_ui_thread
            def apply():
                PA = autoclass('org.kivy.android.PythonActivity')
                LP = autoclass('android.view.WindowManager$LayoutParams')
                PA.mActivity.getWindow().addFlags(LP.FLAG_KEEP_SCREEN_ON)
            apply()
        except Exception as e:
            print('keepon:', e)

    def on_pause(self):
        self.stop_audio()
        return True

    def on_resume(self):
        return True

    def on_stop(self):
        self.stop_audio()

    # ---------- аудио ----------
    def start_audio(self):
        if self.worker is not None:
            return
        self.backend = make_backend()
        if self.looper is None:
            self.looper = Looper(self.backend.sr, self.backend.block)
            with self.looper.lock:
                for k, v in self.pending.items():
                    setattr(self.looper, k, v)
        with self.looper.lock:
            if self.looper.state in ('playing', 'overdub', 'countin', 'rec_first'):
                self.looper.state = 'stopped' if self.looper.loop is not None else 'empty'
        self.worker = AudioWorker(self.backend, self.looper)
        self.worker.start()

    def stop_audio(self):
        w, self.worker = self.worker, None
        if w:
            w.stop_event.set()
            w.join(timeout=2.0)
        self.backend = None

    # ---------- настройки ----------
    def _set(self, **kw):
        self.pending.update(kw)
        if self.looper:
            with self.looper.lock:
                for k, v in kw.items():
                    setattr(self.looper, k, v)

    def set_mode(self, t):
        self._set(mode='tempo' if t == 'По темпу' else 'free')

    def set_beats(self, t):
        self._set(beats=int(t))

    def set_bpm(self, v):
        self._set(bpm=float(v))

    def set_click(self, on):
        self._set(click_on=on)

    def set_countin(self, on):
        self._set(count_in=on)

    def set_monitor(self, on):
        self._set(monitor=on)

    def set_in_gain(self, v):
        self._set(in_gain=float(v))

    def set_out_gain(self, v):
        self._set(out_gain=float(v))

    def set_latency(self, v):
        self._set(latency_ms=float(v), latency_auto=False)

    # ---------- кнопки ----------
    def press_rec(self):
        if self.looper:
            self.looper.rec()

    def press_play(self):
        if self.looper:
            self.looper.play_stop()

    def press_undo(self):
        if self.looper:
            self.looper.undo()

    def press_clear(self):
        if self.looper:
            self.looper.clear()
            self.flash('Луп очищен')

    def press_save(self):
        if not self.looper:
            return
        try:
            d = os.getcwd()
            if platform == 'android':
                from jnius import autoclass
                PA = autoclass('org.kivy.android.PythonActivity')
                ext = PA.mActivity.getExternalFilesDir(None)
                if ext:
                    d = ext.getAbsolutePath()
            path = os.path.join(d, 'loop_%s.wav' %
                                datetime.now().strftime('%Y%m%d_%H%M%S'))
            self.flash('Сохранено: ' + path if self.looper.export_wav(path)
                       else 'Луп пуст')
        except Exception as e:
            self.flash('Ошибка: %s' % e)

    def flash(self, text, sec=4.0):
        self._flash = (text, time.time() + sec)

    # ---------- обновление UI ----------
    def update_ui(self, dt):
        ids = self.root.ids

        if self._flash and time.time() < self._flash[1]:
            ids.status.text = self._flash[0]
            return
        self._flash = None

        if self.worker and self.worker.error:
            ids.status.text = 'ОШИБКА: ' + self.worker.error.strip().splitlines()[-1][:80]
            return
        if not self._perm:
            ids.status.text = 'Нет разрешения на микрофон'
            return
        if self.worker is None:
            self.start_audio()
            return
        if not self.worker.ready or self.looper is None:
            ids.status.text = 'запуск аудио…'
            return

        L = self.looper
        if not self._lat_shown:
            ids.lat.value = min(200, max(0, int(L.latency_ms)))
            self._lat_shown = True

        ids.level.value = min(1.0, L.in_peak * 2.0)
        ids.loopbar.value = L.progress
        ids.status.text = '%s | слоёв: %d | луп: %.2f с' % (
            STATE_RU.get(L.state, L.state), L.layers, L.loop_seconds)
        ids.btn_rec.text = REC_RU.get(L.state, 'REC')
        ids.btn_rec.background_color = ((0.85, 0.2, 0.2, 1)
                                        if L.state in ('rec_first', 'overdub', 'countin')
                                        else (0.6, 0.15, 0.15, 1))
        ids.btn_play.text = 'STOP' if L.state in ('playing', 'overdub') else 'PLAY'


if __name__ == '__main__':
    LooperApp().run()