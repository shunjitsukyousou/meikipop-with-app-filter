# meikipop/utils/texthooker.py
import logging
import threading
import webbrowser

from meikipop.config.config import config

logger = logging.getLogger(__name__)


def open_texthooker_page():
    """Open the texthooker page in the default browser, without holding up the start of the app."""
    url = config.texthooker_url.strip()
    if not config.open_texthooker or not url:
        return
    if not url.lower().startswith(('http://', 'https://')):
        logger.warning(f"Not opening the texthooker page, '{url}' is not a web address.")
        return
    threading.Thread(target=_open, args=(url,), daemon=True, name="Texthooker").start()


def _open(url: str):
    try:
        if not webbrowser.open(url):
            logger.warning(f"No browser found to open {url}")
    except Exception as e:
        logger.warning(f"Could not open {url}: {e}")
