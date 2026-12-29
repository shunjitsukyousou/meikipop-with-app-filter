import hashlib
import io
import os
import threading
import zipfile

import pytest

from meikipop.hook import setup
from meikipop.hook.games import HOOK, OCR_ONLY, GameStore
from meikipop.hook.manager import HookManager
from meikipop.hook.matching import FoldedText, find_in_lines, score
from meikipop.hook.textclean import clean
from meikipop.utils.foreground_app import ForegroundWindow

GAME = '/games/novel/game.exe'
LINES = ["今日はとても天気がいいですね。", "明日は友達と海に行くつもりです。", "彼女は静かに本を閉じて、窓の外を眺めた。",
         "そんなことを言われても、僕にはどうしようもない。", "駅前の喫茶店で待ち合わせをしている。",
         "どこからか懐かしい歌が聞こえてきた。", "約束の時間はとっくに過ぎていた。"]


@pytest.mark.parametrize('raw, expected', [
    ("今今日日はは天天気気", "今日は天気"),
    ("今今今日日日ははは良良良いいい", "今日は良い"),
    ("そうですか、なるほど。そうですか、なるほど。", "そうですか、なるほど。"),
    ("今今日今日は今日はい", "今日はい"),
    ("太郎\n「おはよう」\n太郎\n「おはよう」", "太郎\n「おはよう」"),
    ("<color=#ff0000>赤い</color>花<br>だよ", "赤い花\nだよ"),
    ("\u3000今日は\x01晴れ", "今日は晴れ"),
    # Real repeats stay
    ("ああ、いいですね", "ああ、いいですね"),
    ("はいはい", "はいはい"),
    ("ドキドキ", "ドキドキ"),
    ("人々が集まる", "人々が集まる"),
    ("すももももももものうち", "すももももももものうち"),
    ("「……………」", "「……………」"),
])
def test_clean(raw, expected):
    assert clean(raw) == expected


def look(seen, index, lines):
    found = find_in_lines(seen, index, [FoldedText.of(line) for line in lines])
    return found and found[0].original[found[1]:]


def test_every_character_maps_to_itself():
    for line in LINES:
        for index, char in enumerate(line):
            rest = look(line, index, LINES)
            assert rest is None if char in '、。' else rest == line[index:]


def test_the_hook_corrects_ocr_mistakes():
    assert look("彼女は静かに木を閉じて、窓の外を眺めた", 6, LINES).startswith("本を閉じて")
    assert look("彼女は静かに本を閉じて窓の外を眺めた", 11, LINES).startswith("窓の外")
    assert look("眺めた。", 0, [LINES[2]]) == "眺めた。"


def test_text_that_is_not_hooked_falls_back_to_ocr():
    assert look("設定画面に戻る", 0, LINES) is None
    assert look("はい", 0, LINES) is None


def test_score():
    line = FoldedText.of("太郎\n「今日はとても天気がいいですね」")
    assert score(line, FoldedText.of("今日はとても天気がいしヽですね")) > 0.7
    assert score(line, FoldedText.of(LINES[1])) == 0
    assert score(FoldedText.of("太郎です"), FoldedText.of("太郎です今日は")) == 0, "names are too short"


class FakeHelper:
    made = []

    def __init__(self, folder, on_event, on_exit):
        self.on_event, self.on_exit, self.closing, self.sent = on_event, on_exit, False, []
        FakeHelper.made.append(self)

    def send(self, cmd, **values):
        self.sent.append((cmd, values))
        if cmd == 'hook':
            for pid in values['pids']:
                self.on_event(self, {"event": "connected", "pid": pid})

    def close(self, wait=0):
        self.closing = True

    def crash(self):
        self.on_exit(self)


class FakePlatform:
    pid, path = 77, GAME

    def get_foreground_window(self):
        return ForegroundWindow(1, self.pid, self.path)

    def list_process_ids(self, path):
        return [self.pid] if self.pid else []


@pytest.fixture
def game(tmp_path, monkeypatch):
    monkeypatch.setattr(setup, 'is_ready', lambda folder: True)
    FakeHelper.made = []
    platform = FakePlatform()

    def make():
        manager = HookManager(GameStore(str(tmp_path / 'games.json')), lambda: 'x', lambda: True,
                              lambda: 'japanese', platform=platform, make_helper=FakeHelper)
        manager.lines, manager.messages = [], []
        manager.on_line = lambda path, line: manager.lines.append(line)
        manager.on_message = lambda text, is_warning: manager.messages.append(text)
        return manager

    make.platform = platform
    return make


def text(manager, code, line, ctx=0x51230010):
    helper = FakeHelper.made[-1]
    helper.on_event(helper, {"event": "text", "pid": FakePlatform.pid, "addr": 1, "ctx": ctx, "ctx2": 0,
                             "code": code, "name": code, "text": line})


def play(manager, numbers, code='dialogue'):
    for n in numbers:
        text(manager, code, LINES[n])
        text(manager, 'menu', f"メニューの項目は全部で{n}個あります")
        text(manager, 'name', "太郎")
        manager.on_ocr(["セーブ", LINES[n].replace('本', '木')])


def test_two_matching_lines_choose_the_stream(game):
    manager = game()
    manager.step()
    manager.hook_focused()
    play(manager, [0])
    assert not manager.is_reading(GAME)
    manager.on_ocr([LINES[0]])
    assert not manager.is_reading(GAME), "the same line twice is one line"
    play(manager, [1])
    assert manager.is_reading(GAME)
    assert manager.lines == LINES[:2]
    play(manager, [2])
    assert manager.resolve("彼女は静かに木を閉じて", 6) == (LINES[2], 6)


def test_the_choice_is_saved_and_hooked_again(game):
    manager = game()
    manager.step()
    manager.hook_focused()
    play(manager, [0, 1])
    saved = manager.store.get(GAME)
    assert (saved.mode, saved.stream['code']) == (HOOK, 'dialogue')

    again = game()
    again.step()  # the focus is enough
    text(again, 'dialogue', LINES[3], ctx=0x99990010)  # another address, the same low part
    assert again.is_reading(GAME)
    assert again.lines == [LINES[3]]


def test_a_silent_hook_starts_a_new_search(game):
    manager = game()
    manager.step()
    manager.hook_focused()
    play(manager, [0, 1])
    play(manager, [2, 3, 4, 5, 6, 0], code='new dialogue')
    assert manager.store.get(GAME).stream['code'] == 'new dialogue'


def test_the_choice_of_the_user_stays_while_it_gives_text(game):
    manager = game()
    manager.step()
    manager.hook_focused()
    play(manager, [0, 1])
    menu = next(s for s in manager.streams(GAME) if s.name == 'menu')
    manager.choose_stream(GAME, menu.identity)
    play(manager, [2, 3, 4, 5, 6])
    assert manager.store.get(GAME).stream['code'] == 'menu'


def test_crashes_restart_the_helper_and_then_stop(game):
    manager = game()
    manager.step()
    manager.hook_focused()
    FakeHelper.made[-1].crash()
    assert len(FakeHelper.made) == 2
    assert 'looking' in manager.status(GAME)
    FakeHelper.made[-1].crash()
    FakeHelper.made[-1].crash()
    assert len(FakeHelper.made) == 3
    assert 'OCR' in manager.status(GAME)
    manager.step()
    assert len(FakeHelper.made) == 3, "no endless restarts"


def test_ocr_only_and_forget(game):
    manager = game()
    manager.step()
    manager.set_ocr_only(GAME, True)
    manager.hook_focused()
    assert not FakeHelper.made
    manager.set_ocr_only(GAME, False)
    manager.hook_focused()
    play(manager, [0, 1])
    manager.forget(GAME)
    assert manager.store.get(GAME) is None
    assert ('detach', {'pid': 77}) in FakeHelper.made[-1].sent
    manager.step()
    assert len(FakeHelper.made) == 1
    assert not manager.is_reading(GAME)


def test_anti_cheat_games_are_never_hooked(game, tmp_path):
    (tmp_path / 'EasyAntiCheat').mkdir()
    game.platform.path = str(tmp_path / 'online.exe')
    manager = game()
    manager.step()
    manager.hook_focused()
    assert not FakeHelper.made
    assert manager.store.get(game.platform.path).mode == OCR_ONLY


def fake_dll(version='12.1.4.12'):
    return (b'MZ' + b'\0'.join((b'', *setup._EXPORTS, b''))
            + 'FileVersion\0\0'.encode('utf-16-le') + version.encode('utf-16-le') + b'\0\0')


def make_luna(folder, version='12.1.4.12', leave_out=()):
    for name in setup.REQUIRED_FILES + ('LunaTranslator.exe',):
        place = folder / 'files' / ('LunaHook' if 'Hook' in name or 'Host' in name else '')
        place.mkdir(parents=True, exist_ok=True)
        if name not in leave_out:
            (place / name.replace('Subprocess', 'SubProcess')).write_bytes(fake_dll(version))
    return str(folder)


def test_use_an_existing_folder(tmp_path):
    folder = setup.use_folder(make_luna(tmp_path / 'luna'))
    assert setup.is_ready(folder)
    assert 'LunaTranslator.exe' not in os.listdir(folder)
    setup.remove_old(folder)
    assert os.listdir(setup.INSTALL_ROOT) == [os.path.basename(folder)]


@pytest.mark.parametrize('options, reason', [
    ({'version': '10.17.1.9'}, 'works with version 12'),
    ({'leave_out': ('LunaHook32.dll',)}, 'LunaHook32.dll'),
    ({'leave_out': setup.REQUIRED_FILES}, 'no LunaHook files'),
])
def test_refuse_a_wrong_folder(tmp_path, options, reason):
    with pytest.raises(setup.SetupError, match=reason):
        setup.use_folder(make_luna(tmp_path / 'luna', **options))


class FakeResponse:
    def __init__(self, data):
        self.data = data

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def raise_for_status(self):
        pass

    def iter_content(self, size):
        for i in range(0, len(self.data), 1000):
            yield self.data[i:i + 1000]


def test_download_checks_the_sha256(monkeypatch):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as zf:
        for name in setup.REQUIRED_FILES + ('big.dll',):
            zf.writestr(f'LunaTranslator_x64/files/{name}', fake_dll())
    data = buffer.getvalue()
    monkeypatch.setattr(setup, 'DOWNLOAD_SIZE', len(data))
    before = set(os.listdir(setup.INSTALL_ROOT)) if os.path.isdir(setup.INSTALL_ROOT) else set()
    with pytest.raises(setup.SetupError, match='SHA-256'):
        setup.download(get=lambda *a, **k: FakeResponse(data))
    assert set(os.listdir(setup.INSTALL_ROOT)) == before, "a wrong file leaves nothing behind"

    monkeypatch.setattr(setup, 'DOWNLOAD_SHA256', hashlib.sha256(data).hexdigest())
    folder = setup.download(get=lambda *a, **k: FakeResponse(data))
    assert sorted(os.listdir(folder)) == sorted(setup.REQUIRED_FILES)

    stop = threading.Event()
    stop.set()
    with pytest.raises(setup.Cancelled):
        setup.download(stop=stop, get=lambda *a, **k: FakeResponse(data))
