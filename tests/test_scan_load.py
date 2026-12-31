"""The scan loop must leave the CPU time to cool down."""
import threading
import time
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image, ImageDraw

pytest.importorskip('meikipop.screenshot.screenmanager', exc_type=ImportError)
from meikipop.config.config import config
from meikipop.ocr.ocr import OcrProcessor
from meikipop.screenshot.change import barely_changed
from meikipop.screenshot.screenmanager import ScreenManager
from meikipop.utils.lastest_queue import LatestValueQueue


def shot(array):
    bgra = np.dstack([array[:, :, ::-1], np.full(array.shape[:2], 255, np.uint8)]).tobytes()
    return SimpleNamespace(size=(array.shape[1], array.shape[0]), bgra=bgra, raw=bgra)


def page(*texts, color=(40, 40, 40), size=(1000, 600)):
    image = Image.new('RGB', size, color)
    draw = ImageDraw.Draw(image)
    for i, text in enumerate(texts):
        draw.text((50, 50 + 40 * i), text, fill=(230, 230, 230))
    return np.asarray(image).copy()


def test_noise_and_faint_background_are_no_change():
    old = page('some text')
    noisy = np.clip(old.astype(int) + np.random.default_rng(1).integers(-10, 11, old.shape), 0, 255).astype(np.uint8)
    assert barely_changed(shot(old), shot(noisy))
    assert barely_changed(shot(old), shot(page('some text', color=(52, 52, 52))))


def test_one_small_new_character_is_a_change():
    assert not barely_changed(shot(page('some text')), shot(page('some textE')))
    assert not barely_changed(shot(page('some text')), shot(page('some text', size=(1000, 610))))


class Rig:
    """The real screenshot and OCR threads with a fake screen and a fake, slow OCR."""

    def __init__(self, picture, scan_s=0.15, result=()):
        self.starts, self.ends = [], []
        self.moves = 0
        self.state = SimpleNamespace(running=True, screenshot_trigger_event=threading.Event(),
                                     ocr_queue=LatestValueQueue(), hit_scan_queue=LatestValueQueue(),
                                     screen_lock=threading.RLock())
        self.manager = ScreenManager.__new__(ScreenManager)
        threading.Thread.__init__(self.manager, daemon=True)
        m = self.manager
        m.shared_state, m.input_loop = self.state, SimpleNamespace(get_mouse_pos=self._mouse)
        m.last_scan_end, m.scan_running, m.last_scan_failed = float('-inf'), False, False
        m.last_screenshot = m.last_mouse_pos = None
        m.take_screenshot = picture
        self.ocr = OcrProcessor.__new__(OcrProcessor)
        threading.Thread.__init__(self.ocr, daemon=True)
        o = self.ocr
        o.shared_state, o.screen_manager, o.scan_lock = self.state, m, threading.Lock()
        o.on_result = lambda r: None

        def scan(image):
            self.starts.append(time.perf_counter())
            time.sleep(scan_s)
            self.ends.append(time.perf_counter())
            return result if result is None else list(result)
        o.ocr_backend = SimpleNamespace(NAME='fake', scan=scan)

    def _mouse(self):
        self.moves += 1
        return self.moves, 0

    def run(self, seconds):
        self.manager.start()
        self.ocr.start()
        end = time.perf_counter() + seconds
        while time.perf_counter() < end:  # the mouse moves all the time
            self.state.screenshot_trigger_event.set()
            time.sleep(0.01)
        self.state.running = False
        self.state.screenshot_trigger_event.set()
        self.state.ocr_queue.put(None)
        self.manager.join(2)
        self.ocr.join(2)
        assert not self.manager.is_alive() and not self.ocr.is_alive()


@pytest.fixture
def auto(monkeypatch):
    monkeypatch.setattr(config, 'auto_scan_mode', True)
    monkeypatch.setattr(config, 'auto_scan_on_mouse_move', True)
    monkeypatch.setattr(config, 'focus_scan_only', False)
    monkeypatch.setattr(config, 'auto_scan_interval_seconds', 0.1)


def changing():
    count = iter(range(10 ** 6))
    return lambda: shot(page('EEE ' * (1 + next(count) % 9), size=(400, 200)))


def test_rests_after_a_scan_that_is_slower_than_the_interval(auto):
    rig = Rig(changing())
    rig.run(1.5)
    pauses = [start - end for end, start in zip(rig.ends, rig.starts[1:])]
    assert len(pauses) >= 3
    assert min(pauses) >= 0.095


def test_still_screen_is_scanned_once(auto):
    rig = Rig(lambda: shot(page('text', size=(400, 200)) + np.random.default_rng().integers(0, 5, (200, 400, 3)).astype(np.uint8)))
    rig.run(1)
    assert len(rig.starts) == 1


def test_failed_scan_is_tried_again(auto):
    rng = np.random.default_rng(2)
    rig = Rig(lambda: shot(page('text', size=(400, 200)) + rng.integers(0, 5, (200, 400, 3)).astype(np.uint8)),
              scan_s=0.05, result=None)
    rig.run(1)
    assert len(rig.starts) > 1


def test_hotkey_scans_a_barely_changed_screen(auto, monkeypatch):
    monkeypatch.setattr(config, 'auto_scan_mode', False)
    rng = np.random.default_rng(3)
    rig = Rig(lambda: shot(page('text', size=(400, 200)) + rng.integers(0, 5, (200, 400, 3)).astype(np.uint8)), scan_s=0)
    rig.run(0.5)
    assert len(rig.starts) > 1


def test_meikiocr_gets_the_thread_limit(monkeypatch):
    provider = pytest.importorskip('meikipop.ocr.providers.meikiocr.provider', exc_type=ImportError)
    module, real = provider.meikiocr_module, provider.meikiocr_module.ort
    seen = []
    monkeypatch.setattr(provider, 'MeikiOCR', lambda: seen.append(module.ort.SessionOptions().intra_op_num_threads))
    provider.create_client(1)
    provider.create_client(0)
    assert seen == [1, 0]  # 0: onnxruntime decides
    assert module.ort is real
