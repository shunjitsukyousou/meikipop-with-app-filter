import gc
import zipfile

import pytest

from meikipop.dictionary import store
from meikipop.dictionary.yomitan_banks import has_terms
from meikipop.scripts.import_yomitan_dict_html import StructuredContentConverter


@pytest.mark.parametrize('node, html', [
    ({'tag': 'span', 'content': 'a<b'}, 'a&lt;b'),
    ({'tag': 'span', 'style': {'color': 'red', 'borderStyle': 'solid'}, 'content': 'x'},
     '<span style="color:red">[x]</span>'),
    ({'tag': 'td', 'content': 'x'}, '<td style="border:1px solid">x</td>'),
    ({'tag': 'table', 'style': {'borderWidth': '2px'}, 'content': 'x'}, '<table style="border:2px solid">x</table>'),
    ({'tag': 'div', 'style': {'marginTop': '1em', 'textDecorationLine': ['underline']}, 'content': 'x'},
     '<div style="margin-top:1em">x</div>'),
    ({'tag': 'other', 'style': {'color': 'red', 'borderWidth': '1px'}, 'content': 'x'}, '[x]'),
])
def test_wrappers(node, html):
    converter = StructuredContentConverter()
    first = converter.to_html({'content': node})
    assert first == html
    assert converter.to_html({'content': node}) == first  # from the cache


def test_has_terms(tmp_path):
    for name, expected in (('term_bank_1.json', True), ('term_meta_bank_1.json', False)):
        path = tmp_path / f'{name}.zip'
        with zipfile.ZipFile(path, 'w') as zf:
            zf.writestr(name, '[]')
        with zipfile.ZipFile(path) as zf:
            assert has_terms(zf) is expected


def test_garbage_collector_is_on_again_after_a_problem():
    assert gc.isenabled()
    with pytest.raises(ValueError), store.gc_paused():
        assert not gc.isenabled()
        raise ValueError
    assert gc.isenabled()
