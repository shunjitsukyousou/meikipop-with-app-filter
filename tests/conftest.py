import os
import sys
import tempfile

# The app must not touch the real settings and dictionaries of the person who runs the tests.
_folder = tempfile.mkdtemp(prefix='meikipop-tests-')
for name in ('LOCALAPPDATA', 'WIN_PD_OVERRIDE_LOCAL_APPDATA', 'XDG_DATA_HOME', 'XDG_CONFIG_HOME', 'XDG_CACHE_HOME'):
    os.environ[name] = _folder
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))
