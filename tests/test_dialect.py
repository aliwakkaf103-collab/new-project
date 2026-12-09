from app.dialect import EXAMPLES, GLOSSARY, prompt_block
from app.persona import GENERIC_PERSONA, PERSONA


def test_glossary_and_examples_are_sane():
    assert len(GLOSSARY) >= 40 and GLOSSARY["هلق"] == "الآن" and GLOSSARY["رح"] == "سوف"
    assert len(EXAMPLES) >= 3


def test_block_is_in_both_personas_and_bounded():
    b = prompt_block()
    assert b in PERSONA and b in GENERIC_PERSONA
    assert len(b) < 2200  # keeps the prompt cheap on free-tier models


def test_examples_never_teach_a_refusal_or_use_emdash():
    b = prompt_block()
    for bad in ("ما بقدر", "ما فيني أساعد", "لا أستطيع", "كمساعد", "—"):
        assert bad not in "\n".join(a for _, a in EXAMPLES), bad
    assert "—" not in b


def test_generic_persona_still_formats_with_name():
    assert "{name}" in GENERIC_PERSONA and GENERIC_PERSONA.format(name="سارة").count("سارة") >= 2
