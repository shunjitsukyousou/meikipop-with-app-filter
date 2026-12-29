# meikipop/gui/prepare_dialog.py
"""The window at the first start, while the dictionaries are downloaded or converted."""
from PyQt6.QtCore import QEventLoop, Qt, QThread, pyqtSignal
from PyQt6.QtWidgets import QMessageBox, QProgressDialog

from meikipop.config.config import APP_NAME
from meikipop.dictionary.library import library


class _Worker(QThread):
    step = pyqtSignal(str)
    done = pyqtSignal(list)

    def __init__(self, language):
        super().__init__()
        self.language = language

    def run(self):
        try:
            problems = library.prepare(self.language, self.step.emit)
        except Exception as e:
            problems = [str(e)]
        self.done.emit(problems)


def prepare_dictionaries(language: str):
    """Returns when every dictionary is ready. Shows nothing when there is nothing to do."""
    if not library.needs_preparation(language):
        return
    progress = QProgressDialog("Preparing the dictionaries…", None, 0, 0)
    progress.setWindowTitle(APP_NAME)
    progress.setWindowFlag(Qt.WindowType.WindowCloseButtonHint, False)
    progress.setMinimumDuration(0)
    progress.setMinimumWidth(380)
    progress.show()
    note = "\nThis happens only once and can take a minute."
    problems = []
    loop = QEventLoop()
    worker = _Worker(language)
    worker.step.connect(lambda text: progress.setLabelText(text + note))
    worker.done.connect(lambda found: (problems.extend(found), loop.quit()))
    worker.start()
    loop.exec()
    worker.wait()
    progress.close()
    if problems:
        QMessageBox.warning(None, APP_NAME, "\n".join(problems))
