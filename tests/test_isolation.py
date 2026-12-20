import ast

import pytest

from pilotlog import public


def test_real_mapping():
    index = public.decode((public.ROOT / 'experiments/handwriting/sample-index.json').read_bytes())
    expected = [
        '40.09', '40.02', '30.07', '30.12', '14.04', '30.10', '30.15', '40.14', '20.06', '30.04',
        '14.06', '40.12', '40.19', '40.10', '30.08', '14.03', '14.05', '30.06', '40.05', '30.14',
        '14.07', '40.16', '20.07', '20.02', '14.01', '40.01', '30.20', '20.03', '20.04', '30.17',
        '20.08', '40.08', '40.17', '20.05', '40.13', '40.11', '14.02', '30.03', '20.01', '30.19',
        '30.09', '20.09', '40.03', '30.11', '30.13', '30.18', '30.05', '30.02', '40.15', '40.07',
        '30.16', '30.01', '40.18', '40.04', '40.06',
    ]
    verified = public.verified_index(index)
    assert list(verified) == [f'{i:02}' for i in range(1, 56)]
    assert list(verified.values()) == expected
    assert public.verified_index(dict(reversed(list(index.items())))) == verified
    assert list(public.verified_index(dict(reversed(list(index.items()))))) == list(verified)


@pytest.mark.parametrize('change', [
    'missing', 'extra', 'duplicate', 'swap', 'unknown', 'null', 'type', 'nested',
])
def test_mapping_rejects_any_rebinding(change):
    index = public.decode((public.ROOT / 'experiments/handwriting/sample-index.json').read_bytes())
    if change == 'missing':
        del index['01']
    elif change == 'extra':
        index['56'] = '40.06'
    elif change == 'duplicate':
        index['04'] = index['05']
    elif change == 'swap':
        index['04'], index['05'] = index['05'], index['04']
    elif change == 'unknown':
        index['04'] = '30.99'
    elif change == 'null':
        index['04'] = None
    elif change == 'type':
        index['04'] = 30.12
    else:
        index = {'blue': index}
    with pytest.raises(ValueError):
        public.verified_index(index)


def test_public_module_has_no_external_transport():
    tree = ast.parse(public.ROOT.joinpath("pilotlog/public.py").read_text(encoding="utf-8"))
    imports = {
        alias.name.split(".")[0]
        for node in ast.walk(tree) if isinstance(node, ast.Import)
        for alias in node.names
    } | {
        node.module.split(".")[0]
        for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) and node.module
    }
    assert not imports.intersection({"subprocess", "shutil", "socket", "requests", "httpx"})
    functions = {node.name for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)}
    assert not functions.intersection({"send", "executable"})


def test_unequal_time_and_decimal():
    from pilotlog.core import analyze
    page = {'cells':[{'field':'total','kind':'flight','row':1,'confidence':1,'raw':'1.30'}]}
    assert analyze(page,'ymd','hm_dot')['cells'][0]['value'] == 5400
    assert analyze(page,'ymd','decimal')['cells'][0]['value'] == 4680
    assert analyze(page,'ymd','unknown')['cells'][0]['value'] is None
