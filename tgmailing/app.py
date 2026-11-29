import logging
import msvcrt
import sys
from logging.handlers import RotatingFileHandler

from PyQt6.QtWidgets import QApplication, QMessageBox

from tgmail.storage import DATA
from tgmail.widgets import apply_theme
from tgmail.window import Window


def main():
    app = QApplication(sys.argv)
    apply_theme(app)
    with (DATA / "app.lock").open("a+b") as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            QMessageBox.information(None, "TgMailing", "Приложение уже запущено.")
            return 1
        log = logging.getLogger("tgmail")
        handler = RotatingFileHandler(
            DATA / "tgmail.log", maxBytes=512_000, backupCount=3, encoding="utf-8"
        )
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        log.addHandler(handler)
        log.setLevel(logging.INFO)
        window = Window()
        window.show()
        log.info("Открыто главное окно")
        return app.exec()


if __name__ == "__main__":
    sys.exit(main())
