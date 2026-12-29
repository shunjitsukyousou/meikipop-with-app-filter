import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from types import SimpleNamespace

import pytest
from PIL import Image, ImageDraw

from meikipop.ocr.hit import Hit
from meikipop.ocr.interface import BoundingBox, Paragraph, Word
from meikipop.reading.counter import CharacterCounter, counted_characters
from meikipop.reading.lookups import LookupWatcher
from meikipop.reading.textbox import ChangeDetector, text_of, to_relative, to_screen
from meikipop.reading.tracker import Tracker, normal_url
from meikipop.reading.words import WordStore, sentence_at

A, B, C = "今日はとても天気がいいですね。", "明日は友達と海に行くつもりです。", "彼女は静かに本を閉じた。"


class Reader:
    def __init__(self):
        self.total = 0
        self.counter = CharacterCounter(self._count)

    def _count(self, path, characters):
        self.total += characters

    def read(self, line, seconds=3.0, **options):
        self.counter.add_line('game', line, **options)
        for _ in range(round(seconds / 0.1)):
            self.counter.tick('game', 0.1)
        return self.total


def test_only_kana_and_kanji_count():
    assert counted_characters("「Hello、世界！」ー々 123ｶﾅ") == "世界ー々ｶﾅ"


def test_read_lines_count_once():
    reader = Reader()
    assert reader.read(A) == 14
    assert reader.read(A) == 14
    assert reader.read(B) == 29
    assert reader.read(A) == 29, "the backlog repeats old lines"


def test_skipped_lines_do_not_count():
    reader = Reader()
    for line in (A, B, C):
        reader.read(line, seconds=0.1)
    assert reader.total == 0
    assert reader.read(C) == 11, "the line where the skipping ends is read"


def test_a_backlog_that_was_never_read_does_not_count():
    reader = Reader()
    reader.read(A)
    assert reader.read((B + "\n" + C) * 30) == 14


def test_a_growing_line_counts_once():
    reader = Reader()
    reader.read("今日は", seconds=1)
    reader.read("今日はとても", seconds=1)
    assert reader.read(A) == 14


def test_short_lines_can_come_again():
    reader = Reader()
    reader.read("はい。")
    assert reader.read("はい。") == 2
    for line in (A, B, C):
        reader.read(line)
    assert reader.read("はい。") == 2 + 14 + 15 + 11 + 2


def test_ocr_mistakes_are_the_same_line():
    reader = Reader()
    reader.read(C, from_ocr=True)
    reader.read("彼女は静かに木を閉じた。", from_ocr=True)
    assert reader.read(C) == 11, "also when the hook takes over"


def test_no_time_without_focus():
    reader = Reader()
    reader.counter.add_line('game', A)
    reader.counter.tick('other', 9)
    reader.counter.tick(None, 9)
    assert reader.total == 0


def test_the_box_follows_the_window():
    box = to_relative((300, 500, 400, 100), (100, 100, 1000, 800))
    assert box == [0.2, 0.5, 0.4, 0.125]
    assert to_screen(box, (0, 0, 2000, 1600)) == (400, 800, 800, 200)
    assert to_relative((0, 0, 50, 50), (100, 100, 1000, 800)) is None


def test_the_box_is_read_when_the_text_stands_still():
    def picture(width):
        image = Image.new('RGB', (480, 120), 'black')
        ImageDraw.Draw(image).rectangle((10, 40, 10 + width, 70), fill='white')
        return image

    detector = ChangeDetector()
    steps = [(0, False), (100, False), (200, False), (200, True), (200, False), (300, False), (300, True)]
    assert [detector.is_ready(picture(w), i * 0.3) for i, (w, _) in enumerate(steps)] == [r for _, r in steps]


def test_the_box_ignores_furigana():
    def line(text, y, height):
        box = BoundingBox(0.5, y, 0.8, height)
        return Paragraph(text, [Word(text, '', box)], box, False)

    assert text_of([line("二行目", 0.8, 0.2), line("ふりがな", 0.1, 0.08), line("一行目", 0.3, 0.2)]) == "一行目\n二行目"


def test_lookups_count_once_per_line():
    lookups, words = [], []
    watcher = LookupWatcher(lambda: lookups.append(1), lambda entry, hit: words.append(entry.written_form))
    word = SimpleNamespace(written_form='本', reading='ほん')
    other = SimpleNamespace(written_form='静か', reading='しずか')
    hit = Hit(C, 6)
    watcher.tick(word, hit, 0.0)
    watcher.tick(word, hit, 0.4)
    assert not lookups
    watcher.tick(word, hit, 0.5)
    assert (len(lookups), words) == (1, [])
    watcher.tick(word, hit, 1.0)
    watcher.tick(word, hit, 5.0)
    assert (len(lookups), words) == (1, ['本'])
    watcher.tick(None, None, 6.0)
    watcher.tick(word, hit, 7.0)
    watcher.tick(word, hit, 7.6)
    assert len(lookups) == 1, "the same word in the same line"
    watcher.tick(other, hit, 8.0)
    watcher.tick(other, hit, 8.6)
    assert len(lookups) == 2, "another word in the same line"
    watcher.tick(word, Hit("この本は面白い。", 2), 9.0)
    watcher.tick(word, Hit("この本は面白い。", 2), 9.6)
    assert len(lookups) == 3, "the same word in another line"


def test_words_count_once_per_day(tmp_path):
    store = WordStore(str(tmp_path / 'words.sqlite3'))
    assert store.all('japanese') == []
    store.add('japanese', '本', 'ほん', '一', '2026-12-01')
    store.add('japanese', '本', 'ほん', '二', '2026-12-01')
    store.add('japanese', '猫', 'ねこ', '三', '2026-12-01')
    store.add('japanese', '猫', 'ねこ', '四', '2026-12-02')
    store.add('chinese', '本', 'běn', '五', '2026-12-02')
    assert [(w.word, w.days, w.sentence) for w in store.all('japanese')] == [('猫', 2, '四'), ('本', 1, '二')]
    store.remove('japanese', '猫', 'ねこ')
    assert [w.word for w in store.all('japanese')] == ['本']
    store.clear()
    assert store.all('japanese') == store.all('chinese') == []


def test_sentence():
    line = "「そうか。彼は本を読んだ。」と言った。"
    assert sentence_at(line, line.index('本')) == "彼は本を読んだ。」"
    assert sentence_at(line, 1) == "「そうか。"
    assert sentence_at(line, len(line) - 2) == "と言った。"
    assert sentence_at("本", 0) == "本"


@pytest.fixture
def server():
    """Answers like NihongoTracker."""
    received = []

    class Handler(BaseHTTPRequestHandler):
        answer = {"added": True}

        def do_POST(self):
            received.append((self.path, json.loads(self.rfile.read(int(self.headers['Content-Length'])))))
            self._send(self.answer)

        def do_GET(self):
            self._send([])

        def _send(self, value):
            data = json.dumps(value).encode()
            self.send_response(200)
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *_):
            pass

    http = HTTPServer(('127.0.0.1', 0), Handler)
    threading.Thread(target=http.serve_forever, daemon=True).start()
    yield SimpleNamespace(url=f'http://localhost:{http.server_port}', received=received, handler=Handler)
    http.shutdown()


def test_tracker_sends_only_numbers(server):
    tracker = Tracker(lambda: True, lambda: server.url)
    tracker.add('C:\\game.exe', characters=14)
    tracker.add('C:\\game.exe', characters=15, lookups=1)
    tracker.send()
    tracker.send()
    assert server.received == [('/api/play-sessions/characters',
                                {"path": 'C:\\game.exe', "characters": 29, "lookups": 1})]
    assert Tracker.test(server.url).startswith('✓')


def test_tracker_keeps_counts_until_a_session_is_open(server):
    tracker = Tracker(lambda: True, lambda: server.url)
    server.handler.answer = {"added": False}
    tracker.add('game', characters=10)
    tracker.send()
    server.handler.answer = {"added": True}
    tracker.add('game', characters=5)
    tracker.send()
    tracker.send()
    assert [body["characters"] for _, body in server.received] == [10, 15]


def test_tracker_survives_a_closed_app():
    url = ['http://127.0.0.1:9']
    tracker = Tracker(lambda: True, lambda: url[0])
    tracker.add('game', characters=10)
    tracker.send()
    assert tracker._waiting['game'].characters == 10


def test_tracker_off_sends_nothing(server):
    tracker = Tracker(lambda: False, lambda: server.url)
    tracker.add('game', characters=10)
    tracker.send()
    assert server.received == []


def test_only_this_computer():
    assert normal_url('localhost:3000/') == 'http://127.0.0.1:3000'
    assert normal_url('http://127.0.0.1:3000') == 'http://127.0.0.1:3000'
    for address in ('http://example.com', '192.168.0.5:3000', 'ftp://localhost', 'http://localhost:x', ''):
        assert normal_url(address) is None
