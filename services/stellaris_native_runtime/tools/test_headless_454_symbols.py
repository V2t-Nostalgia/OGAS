"""Guard the reviewed new-galaxy bindings, separately from live acceptance."""
import re
from pathlib import Path

from headless_experiment import EXACT_BUILDS


def test_new_galaxy_bindings_are_complete_unique_and_exact_build():
    header = (Path(__file__).parent / 'headless/stellaris_4_5_4_symbols.h').read_text()
    entries = re.findall(r'\{ "([^"]+)", (0x[0-9a-f]+)UL \}', header)
    bindings = {name: int(address, 16) for name, address in entries}
    assert len(bindings) == len(entries)
    assert bindings['_ZN10CGameState17GenerateNewGalaxyEi'] == 0xA19440
    assert bindings['_ZN12CStaticLexer9GetStringEi'] == 0x31C04C0
    assert bindings['_ZN16CGalaxyGenerator26GenerateFromRandomScenarioERK20CGalaxyConfigurationR12CCrudeRandom'] == 0x150F980
    # Dynamic console lookup needs these exact reviewed handlers too.
    assert bindings['_Z14OnExecute_PlayRK9CPdxArrayI7CStringiE'] == 0x1AE8440
    assert bindings['_Z18OnExecute_MineralsRK9CPdxArrayI7CStringiE'] == 0x1AEFAA0
    assert bindings['_Z15OnExecute_EventRK9CPdxArrayI7CStringiE'] == 0x1B03170
    assert bindings['_Z16OnExecute_EffectRK9CPdxArrayI7CStringiE'] == 0x1B10240
    digest = re.search(r'ogas_recovered_sha256\[32\] = \{([^}]+)\}', header)
    assert digest is not None
    actual = bytes(int(value.strip(), 16) for value in digest[1].split(',')).hex()
    assert actual == EXACT_BUILDS['4.5.4'][0]
    assert actual != EXACT_BUILDS['4.5.2'][0]
