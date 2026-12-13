"""Role-scoped SHA-256 digests of the frozen pre-D021 and first-round generated prompts."""
from hashlib import sha256


_GENERATED = {
    'supreme_leader': {
        '2976c8ec3f5b7f2b304d50b56b254c8ec3f312653329845b7afca878e4bb1437',
        'd2696637889baf4e9ed840b290b11fbd422ee79ce1b0e21f3f2020bf54e3bfb7',
        'f548ccce923d0e7df70dfa8a8b23f6b0556757c12ef0de7f7e1c026a4ad1f2a7',
        '8ba2015e536d2236f4817794be40acbd3b2c074909173ecd9eeb4f4dc96b17ec',
    },
    'economy': {
        '4d50f7f3fd56d908c183e2df7314cd8d7eb02146cf4654deeff5b734baaa6b53',
        '1dbf389b8230a2dda4a0f18968342ee06b9a6786ea8713cdba40d2c582688a9f',
        '40996c71796f8728a8fb45775b78fe15fe11dbc4cc51db4b491cef7afacd1b1a',
        '20269ef5f37571aecb91362ef3812390617ecb1c991e273fcaee871b8582b557',
    },
    'military': {
        '2f0d033ebdf6ed7f19faa9d8e6ca09bd1c126d85a53b7757dd2523c014e049b0',
        '6ea297ca5eb8f326c1f85f2e97d9a4db6f3da45378fbbc682c6dac6205c7d65a',
        '57f62cd6f3242cc73af1ed9a14856d42d96e2375df2730224969fe971e31c2a1',
        '43d1a6de925c4a8f0c135ad7bf204e5fba78b6a24b21ccfa3584a4f3d2db7078',
    },
    'diplomacy': {
        '3584bb11e94d565df38051a04f6fb18a8aacf917a62900d3873dfee2211ba0b9',
        'c8c078799a1e315cf96ce672e4d8176f32691f802ecc6d292274b0e238301a82',
        '4012931d08b21c506c70baccffaf4ec40997be7597f1399ebfa90f3a612cc672',
        '86922448d4993766b62ea398bcf2ae586944686dd427e25008562c4ba1604ea6',
    },
    'expert/0': {
        'c2b91f34a4812e8186c4ab53d44b68880ea9a73a61be6beeb43f5f0766726672',
        '72fe63e77d11cd0b2c8d290c6249ffe2bfad0fee34aec04e066608f23d4bc0d4',
        '2c78d1f9fe0e59feb580a9c5f4edfa5897045c35fc9e3e0c618d64b90d8729c6',
        '8571a0ae4a776453d9e3e3627a26aced3bd871656c7700bc2298af2ebda708f6',
    },
    'expert/1': {
        '24df1c1bae35b0c256f16b45997d6cd20106a711a983ec5686e3d588db1b8869',
        'be3a2c6587a573a14d5254eddbd1f1ac7b5ed74d8383448fa2cbd5424e627223',
        'a394d9485309b9343447d784754b0ce9705b0ea69afdce5d96f4a25b8bd9c6db',
        '70437052f2a5f478453f7d8a3a76d312f9eb1381ed4bcdcf3121f315c8ca9398',
    },
    'expert/2': {
        'd93634effaff897eb6a28a6970eebd483d6ccf7d3e0d92979a2b8cf86347c1f5',
        '5b93317e7fb847b17b9a70e2f9e447cf3007131fd61b13c5f22a73111bec22db',
        'dd9a1d663444055b80d9df07987fb06bfdbe448553253ae5207fb9a3d45c8897',
        'a6ee400279016e2ab3e06a70c4f9f95f1456486a57872da80ac7f02fdfbc785e',
    },
}


def saved_user_instructions(role, prompt):
    """Treat only a byte-identical generated value as empty user instructions."""
    if isinstance(prompt, str) and sha256(prompt.encode("utf-8")).hexdigest() in _GENERATED.get(role, ()):
        return ""
    return prompt
