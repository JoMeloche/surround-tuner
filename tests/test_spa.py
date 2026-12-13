from surround_tuner.engine.spa import Raw, dump_document, dumps


def test_scalars_and_quoting():
    assert dumps(True) == "true"
    assert dumps(None) == "null"
    assert dumps(0.5) == "0.5"
    assert dumps(1e-7) == "0.0000001"
    assert dumps('a "b"') == '"a \\"b\\""'
    assert dumps(Raw("nofail")) == "nofail"


def test_keys_with_spaces_are_quoted():
    out = dumps({"node.name": "x", "Delay (s)": 0.1})
    assert "node.name = " in out
    assert '"Delay (s)" = 0.1' in out


def test_inline_lists():
    assert dumps(["FL", "FR"]) == '[ "FL" "FR" ]'


def test_document():
    text = dump_document({"context.modules": []})
    assert text.strip() == "context.modules = [ ]"
